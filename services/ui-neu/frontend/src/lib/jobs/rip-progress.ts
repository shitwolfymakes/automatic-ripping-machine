// The job detail payload carries tracks but not the dashboard's rip_progress
// summary, so derive the same summary from the tracks.
import type { JobView, RipProgressSummary, TrackView } from '$lib/types/api.gen';

export function ripProgressFromTracks(tracks: Pick<TrackView, 'id' | 'index' | 'status'>[]): RipProgressSummary {
	// A skipped track was unticked at Start of a per-title rip and is never read: it is no rip work.
	const ordered = tracks.filter((t) => t.status !== 'skipped').sort((a, b) => a.index - b.index);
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
export function isVideoDisc(job: Pick<JobView, 'disc_type'>): boolean {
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
	return liveTrackId === null ? isVideoDisc(job) : liveTrackId === track.id;
}
