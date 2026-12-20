// The track-edit bodies the job page sends: the custom filename, the episode
// and the title override; pure, so each rule is tested without the component.
import type { TrackEditRequest } from '$lib/types/api.gen';

type TrackEdit = Omit<TrackEditRequest, 'track_id'>;

/**
 * The typed episode number: a number, or null when blank or not a finite
 * number.
 */
export function parseEpisodeNumber(raw: string): number | null {
	const trimmed = raw.trim();
	const n = trimmed === '' ? null : Number(trimmed);
	return Number.isFinite(n) ? n : null;
}

/** The trimmed custom filename; null when blank, which returns the track to the template's name. */
export function trackFilenameBody(raw: string): TrackEdit {
	return { custom_filename: raw.trim() || null };
}

/** The episode number (null when blank or not a number) and the trimmed episode name (null when blank). */
export function trackEpisodeBody(f: { episodeNumber: string; episodeName: string }): TrackEdit {
	return { episode_number: parseEpisodeNumber(f.episodeNumber), episode_name: f.episodeName.trim() || null };
}

/**
 * The trimmed title; the year as a number, `undefined` when blank or not a
 * number; role `episode` for Series and `main` for Movie; the trimmed poster,
 * `undefined` when blank; the trimmed edition, null when blank so a stored one
 * is cleared.
 */
export function trackTitleBody(f: {
	title: string;
	year: string;
	type: 'movie' | 'series';
	posterUrl: string;
	edition: string;
}): TrackEdit {
	const yr = f.year.trim() ? Number(f.year.trim()) : undefined;
	const role = f.type === 'series' ? 'episode' : 'main';
	return {
		title: f.title.trim(),
		year: Number.isFinite(yr) ? yr : undefined,
		role,
		poster_url: f.posterUrl.trim() || undefined,
		edition: f.edition.trim() || null
	};
}
