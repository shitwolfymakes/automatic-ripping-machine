// The job detail payload carries tracks but not the dashboard's rip_progress
// summary, so derive the same summary from the tracks.
import type { LiveSample } from '$lib/live/feeds';
import type { JobView, RipProgressSummary, TrackView } from '$lib/types/api.gen';

export function ripProgressFromTracks(tracks: Pick<TrackView, 'id' | 'index' | 'status'>[]): RipProgressSummary {
	// A skipped track (unticked before a per-title rip reached it) and a cancelled one are no rip work.
	const ordered = tracks
		.filter((t) => t.status !== 'skipped' && t.status !== 'cancelled')
		.sort((a, b) => a.index - b.index);
	const current = ordered.findIndex((t) => t.status === 'in_progress');
	return {
		tracks_total: ordered.length,
		tracks_done: ordered.filter((t) => t.status === 'done').length,
		tracks_failed: ordered.filter((t) => t.status === 'failed').length,
		current_track_id: current === -1 ? null : ordered[current].id,
		current_track_index: current === -1 ? null : current + 1
	};
}

/**
 * The rip_progress the job page's stage rail reads. The backend fills
 * rip_progress only while a job is ripping, so the page derives it from the
 * tracks only then; for every other status it passes the job's own value, and
 * the job page and the dashboard card see the same input.
 */
export function railRipProgress(
	job: Pick<JobView, 'status' | 'rip_progress'>,
	tracks: Pick<TrackView, 'id' | 'index' | 'status'>[]
): RipProgressSummary | null {
	if (job.status !== 'ripping') return job.rip_progress ?? null;
	return job.rip_progress ?? ripProgressFromTracks(tracks);
}

/** Whether the disc is a DVD or Blu-ray, whose rip is MakeMKV; a CD rips with abcde. */
export function isMakemkvRipDisc(job: Pick<JobView, 'disc_type'>): boolean {
	return job.disc_type === 'dvd' || job.disc_type === 'bluray';
}

/**
 * Whether a track shows its own rip row: the job is ripping and the track is in progress, and
 * it is the track the latest rip report names. A CD marks every row in progress, so the report's
 * track decides; before any report only a video disc, which has one title in progress, shows it.
 */
export function showsRipRow(
	job: Pick<JobView, 'status' | 'disc_type'>,
	track: Pick<TrackView, 'id' | 'status'>,
	liveTrackId: string | null
): boolean {
	if (job.status !== 'ripping' || track.status !== 'in_progress') return false;
	return liveTrackId === null ? isMakemkvRipDisc(job) : liveTrackId === track.id;
}

/** A per-track rip sample the row may draw, with the attempt it belongs to. */
export interface CurrentRipSample {
	live: LiveSample;
	attempts: number;
}

/**
 * The reported rip sample when it is current for a track on its `attempts`-th rip attempt, else null.
 *
 * A sample from an earlier attempt (the hub replays the last frame for a minute, and the store keeps the old
 * attempt's sample through a retry) or one naming no attempt is no sample: the row waits and the high-water
 * is not noted. A sample from a later attempt is current: the backend bumps attempts when a title starts
 * without an event, so the page's count lags the ripper's frames until its next poll. The result keeps the
 * attempt the sample names, so a high-water keyed by it is not reset when the page catches up.
 */
export function currentRipSample(reported: LiveSample | null, attempts: number): CurrentRipSample | null {
	if (!reported || reported.attempts == null || reported.attempts < attempts) return null;
	return { live: reported, attempts: reported.attempts };
}

/**
 * The job-level rip sample a track's row draws, else null: only for a rip that has never sent per-track
 * figures (a data disc copied with dd, a MakeMKV full-disc backup, a CD whose tracks have no duration), while
 * the latest report names the track. A MakeMKV title rip sends the disc-wide fraction naming the new title
 * before its first `track_pct`, so once the job has sent per-track figures a row without its own sample waits.
 */
export function jobRipFallback(
	jobRip: LiveSample | null,
	sendsTrackFigures: boolean,
	trackId: string
): LiveSample | null {
	if (sendsTrackFigures || jobRip?.trackId !== trackId) return null;
	return jobRip;
}
