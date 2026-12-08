"""Job-log events the backend emits: small pure message builders and the thin emitters that log them."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from arm_backend.track_labels import TrackLabel, track_label, track_position
from arm_common import IdentifyAttemptOutcome, IdentifyAttemptStep, Job, JobStatus, Track
from arm_common.log_format import elapsed, human_duration, human_size
from arm_common.logging import log_event, with_log_context

if TYPE_CHECKING:
    from arm_common.schemas import IdentifyAttempt, IdentifyMatch
    from arm_common.schemas.job_metadata import MatchCandidate

logger = logging.getLogger("arm_backend.job_events")

_PROVIDER_NAMES: dict[str, str] = {
    "musicbrainz": "MusicBrainz",
    "tmdb": "TMDB",
    "omdb": "OMDb",
    "tvmaze": "TVmaze",
    "tvdb": "TVDB",
    "arm_server": "ARM server",
    "thediscdb": "TheDiscDB",
}
_METHOD_NAMES: dict[str, str] = {
    "disc_id": "disc ID",
    "fingerprint": "fingerprint",
    "title": "title search",
    "imdb": "IMDb lookup",
    "release": "release",
}


def _provider_name(provider: str) -> str:
    return _PROVIDER_NAMES.get(provider, provider)


def identified_message(
    title: str | None, year: int | None, provider: str, method: str, artist: str | None = None
) -> str:
    """`identified: <artist> - <title> (<year>), <Provider> <method>`, naming how the disc was recognised."""
    name = title or "untitled"
    named = f"{artist} - {name}" if artist else name
    shown = f"{named} ({year})" if year else named
    return f"identified: {shown}, {_provider_name(provider)} {_METHOD_NAMES.get(method, method)}"


# What happens next to a disc that missed identification, as the not-identified line states it.
MISS_WAITS_FOR_IDENTIFICATION = "waiting for identification"
MISS_RIPS_UNIDENTIFIED = "ripping as unidentified"
MISS_WAITS_FOR_REVIEW = "waiting for review"
MISS_RIPS_AFTER_COUNTDOWN = "ripping when the review countdown ends"


def not_identified_message(provider: str | None, reason: str, outcome: str = MISS_WAITS_FOR_IDENTIFICATION) -> str:
    """`not identified: <Provider>: <reason>; <what happens next>`, the outcome being one of the `MISS_*` phrases."""
    cause = f"{_provider_name(provider)}: {reason}" if provider else reason
    return f"not identified: {cause}; {outcome}"


def _season_label(season: int | None, episodes: tuple[int, int] | None) -> str:
    """` S1E1-E5` (` S1E3` for one episode, ` S1` without episode numbers, empty without a season)."""
    if season is None:
        return ""
    if episodes is None:
        return f" S{season}"
    first, last = episodes
    return f" S{season}E{first}" + (f"-E{last}" if last != first else "")


def episodes_matched_message(
    matched: int, unmatched: int, series: str | None, season: int | None, episodes: tuple[int, int] | None = None
) -> str:
    """`matched 5 titles to <series> S1E1-E5 (1 unmatched)`; `episodes` is the first and last episode number."""
    noun = "title" if matched == 1 else "titles"
    target = series or "an unnamed show"
    return f"matched {matched} {noun} to {target}{_season_label(season, episodes)} ({unmatched} unmatched)"


_KEYED_STEPS = frozenset({IdentifyAttemptStep.TITLE, IdentifyAttemptStep.FINGERPRINT, IdentifyAttemptStep.IMDB})


def miss_cause(attempt: IdentifyAttempt | None) -> tuple[str | None, str]:
    """The provider and reason of the lookup attempt a miss ended on; no attempt means no source answered."""
    if attempt is None:
        return None, "no source answered"
    detail = attempt.get("detail") or attempt["outcome"]
    if attempt["outcome"] == IdentifyAttemptOutcome.MISS and attempt["step"] in _KEYED_STEPS:
        detail = f"no match for {detail}"
    return attempt["source"], detail


def _searched_title(match: IdentifyMatch) -> str | None:
    return match.queries[0].text if match.queries else None


def _closest(top: MatchCandidate) -> str:
    year = f" ({top.year})" if top.year is not None else ""
    return f"{top.title}{year}, score {top.score:.0f}"


def weighted_miss_cause(match: IdentifyMatch) -> tuple[str | None, str]:
    """The provider and reason of a miss the weighted title search decided: no candidate scored high enough. The
    reason names the searched title and the closest candidate, as the review card does."""
    top = match.candidates[0] if match.candidates else None
    searched = _searched_title(match)
    reason = f'no close match for "{searched}"' if searched else "no close match"
    if top is not None:
        reason = f"{reason}; closest: {_closest(top)}"
    return (top.provider if top is not None else None), reason


def shortlisted_message(match: IdentifyMatch, outcome: str) -> str:
    """`shortlisted: 2 close candidates for "Total Recall"; best: Total Recall (1990), score 72; <what happens next>`."""
    searched = _searched_title(match)
    target = f' for "{searched}"' if searched else ""
    best = f"; best: {_closest(match.candidates[0])}" if match.candidates else ""
    return f"shortlisted: {match.shortlist} close candidates{target}{best}; {outcome}"


def held_hit_reason(kind: str, title: str, ambiguous_toc: bool) -> str:
    """Why a hit waits for the operator instead of being applied."""
    why = "several releases fit the track layout" if ambiguous_toc else "auto-apply off"
    return f"{kind} hit {title!r} held for confirmation ({why})"


def previously_ripped_reason(previous_job_id: str) -> str:
    """Why a disc waits: an earlier job already ripped it."""
    return f"disc already ripped as {previous_job_id}"


def _track_name(label: TrackLabel) -> str:
    """`track 1/19` with the quoted title when the job's identity gives one."""
    base = track_position(label)
    return f'{base} "{label.title}"' if label.title else base


def track_ripped_message(label: TrackLabel, size_bytes: int | None, duration_seconds: int | None) -> str:
    """`track 1/19 "<title>" ripped (41.1 MB, 4:04)`."""
    return f"{_track_name(label)} ripped ({human_size(size_bytes)}, {human_duration(duration_seconds)})"


def track_failed_message(label: TrackLabel, error: str) -> str:
    """`track 7/19 "<title>" failed: <error>`."""
    return f"{_track_name(label)} failed: {error}"


def rip_completed_message(done: int, total: int, elapsed_seconds: float | None, *, rip_failed: bool = False) -> str:
    """`rip complete: 19/19 tracks in 6m42s` (`rip failed: 0/6 tracks …` when nothing was ripped); no `in …` without a start."""
    suffix = "" if elapsed_seconds is None else f" in {elapsed(elapsed_seconds)}"
    return f"rip {'failed' if rip_failed else 'complete'}: {done}/{total} tracks{suffix}"


def session_applied_message(session_name: str, source: str, task_count: int) -> str:
    """`Music to FLAC applied (manual): 19 transcodes queued`."""
    noun = "transcode" if task_count == 1 else "transcodes"
    return f"{session_name} applied ({source}): {task_count} {noun} queued"


def session_completed_message(done: int, failed: int, total: int, *, cancelled: int) -> str:
    """`transcode complete: 17/19 (1 failed, 1 stopped)`; `transcode failed: 0/19` when nothing was
    transcoded and something failed; `transcode stopped: 0/19` when every task was stopped."""
    if done == 0:
        return f"transcode {'failed' if failed else 'stopped'}: {done}/{total}"
    gaps = []
    if failed:
        gaps.append(f"{failed} failed")
    if cancelled:
        gaps.append(f"{cancelled} stopped")
    suffix = f" ({', '.join(gaps)})" if gaps else ""
    return f"transcode complete: {done}/{total}{suffix}"


def log_identified(job: Job, provider: str, method: str, artist: str | None = None) -> None:
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "identify.resolved",
            identified_message(job.title, job.year, provider, method, artist),
            artist=artist,
            title=job.title,
            year=job.year,
            media_type=job.media_type.value if job.media_type else None,
            provider=provider,
            method=method,
        )


def log_not_identified(
    job: Job, provider: str | None, reason: str, outcome: str = MISS_WAITS_FOR_IDENTIFICATION
) -> None:
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "identify.missed",
            not_identified_message(provider, reason, outcome),
            provider=provider,
            reason=reason,
        )


def log_shortlisted(job: Job, match: IdentifyMatch, outcome: str) -> None:
    """Several close titles fit the weighted search: the operator picks one."""
    top = match.candidates[0] if match.candidates else None
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "identify.shortlisted",
            shortlisted_message(match, outcome),
            provider=top.provider if top is not None else None,
            searched=_searched_title(match),
            shortlist=match.shortlist,
        )


def log_identify_held(job: Job, reason: str) -> None:
    with with_log_context(job_id=job.id):
        log_event(logger, "identify.held", f"held: {reason}", reason=reason)


def log_auto_picked(job: Job, title: str, year: int | None, score: float) -> None:
    """The weighted search offered a close shortlist and the "pick the best" switch applied its top row."""
    named = f"{title} ({year})" if year is not None else title
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "identify.auto_picked",
            f"several titles fit closely; applied the top one, {named!r} (score {score:.0f})",
            title=title,
            year=year,
            score=score,
        )


def log_disc_removed(job: Job) -> None:
    """The disc left the drive while the job waited to rip, so the job was abandoned."""
    with with_log_context(job_id=job.id):
        log_event(logger, "job.disc_removed", "disc removed from the drive; job abandoned")


def log_disc_replaced(job: Job) -> None:
    """A different disc went into the drive while the job waited to rip, so the job was abandoned."""
    with with_log_context(job_id=job.id):
        log_event(logger, "job.disc_replaced", "a different disc went into the drive; job abandoned")


def log_episodes_matched(
    job: Job,
    matched: int,
    unmatched: int,
    series: str | None,
    season: int | None,
    episodes: tuple[int, int] | None = None,
) -> None:
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "episodes.matched",
            episodes_matched_message(matched, unmatched, series, season, episodes),
            matched=matched,
            unmatched=unmatched,
            series=series,
            season=season,
        )


def log_track_ripped(job: Job, track: Track, tracks: Sequence[Track]) -> None:
    label = track_label(job, track, tracks)
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "track.ripped",
            track_ripped_message(label, track.size_bytes, track.duration_seconds),
            track_index=label.index,
            track_total=label.total,
            title=label.title,
            size_bytes=track.size_bytes,
            duration_seconds=track.duration_seconds,
        )


def log_track_failed(job: Job, track: Track, tracks: Sequence[Track]) -> None:
    label = track_label(job, track, tracks)
    error = track.last_error or "unknown error"
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "track.failed",
            track_failed_message(label, error),
            level=logging.WARNING,
            track_index=label.index,
            track_total=label.total,
            title=label.title,
            error=error,
        )


def log_track_rip_cancelled(job: Job, track: Track, tracks: Sequence[Track]) -> None:
    """The operator cancelled one title of the rip under way (D95); the ripper stops or skips its read."""
    label = track_label(job, track, tracks)
    with with_log_context(job_id=job.id, track_id=track.id):
        log_event(
            logger,
            "track.rip_cancelled",
            f"{_track_name(label)} rip cancelled by the operator",
            track_index=label.index,
            track_total=label.total,
            title=label.title,
            track_status=track.status.value,
        )


def log_rip_all_cancelled(job: Job) -> None:
    """Every title the rip was for was cancelled, so the job ended abandoned."""
    with with_log_context(job_id=job.id):
        log_event(logger, "rip.all_cancelled", "every title was cancelled; job abandoned")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def log_rip_completed(job: Job, done: int, failed: int, total: int) -> None:
    elapsed_seconds = None if job.started_at is None else (_now() - job.started_at).total_seconds()
    rip_failed = job.status == JobStatus.FAILED
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "rip.completed",
            rip_completed_message(done, total, elapsed_seconds, rip_failed=rip_failed),
            level=logging.WARNING if rip_failed else logging.INFO,
            done=done,
            failed=failed,
            total=total,
            status=job.status.value,
            elapsed_seconds=elapsed_seconds,
        )


def log_session_applied(
    job: Job, session_name: str, source: str, task_count: int, *, session_application_id: str | None = None
) -> None:
    with with_log_context(job_id=job.id, session_application_id=session_application_id):
        log_event(
            logger,
            "session.applied",
            session_applied_message(session_name, source, task_count),
            session=session_name,
            source=source,
            task_count=task_count,
        )


def log_session_completed(
    job: Job, done: int, failed: int, total: int, *, cancelled: int, session_application_id: str | None = None
) -> None:
    with with_log_context(job_id=job.id, session_application_id=session_application_id):
        log_event(
            logger,
            "session.completed",
            session_completed_message(done, failed, total, cancelled=cancelled),
            level=logging.WARNING if failed else logging.INFO,
            done=done,
            failed=failed,
            cancelled=cancelled,
            total=total,
        )


def log_job_transcodes_cancelled(job: Job, count: int, *, withdrawn: int = 0) -> None:
    """The operator cancelled every running or queued transcode task of the job, and withdrew its parked
    sessions."""
    with with_log_context(job_id=job.id):
        log_event(
            logger, "job.transcodes_cancelled", "transcodes cancelled by the operator", tasks=count, withdrawn=withdrawn
        )


def log_titles_retry(job: Job) -> None:
    """The operator asked MakeMKV to read the titles of a disc it could not read again."""
    with with_log_context(job_id=job.id):
        log_event(logger, "titles.retry", "title read retried: MakeMKV reads the disc again")


# How the operator chose to copy a disc MakeMKV could not read, as the titles.whole_disc line states it.
WHOLE_DISC_COPIES: dict[str, str] = {"data": "as a data disc", "iso": "as a full-disc ISO image"}


def log_whole_disc_rip(job: Job, copy_as: str, session_id: str) -> None:
    """`MakeMKV could not read the disc; ripping it as a data disc`: the operator's way past a failed title read."""
    with with_log_context(job_id=job.id):
        log_event(
            logger,
            "titles.whole_disc",
            f"MakeMKV could not read the disc; ripping it {WHOLE_DISC_COPIES[copy_as]}",
            copy_as=copy_as,
            session=session_id,
        )


def log_job_abandoned(job: Job, delete_raw: bool) -> None:
    """The operator abandoned the job; the ripper gives the disc back."""
    with with_log_context(job_id=job.id):
        log_event(logger, "job.abandoned", "abandoned by the operator", delete_raw=delete_raw)
