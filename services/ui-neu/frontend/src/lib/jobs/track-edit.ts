// The track-edit bodies the job page sends: the custom filename, the episode
// and the title override; pure, so each rule is tested without the component.
import type { TrackEditRequest } from '$lib/types/api.gen';

export type TrackEdit = Omit<TrackEditRequest, 'track_id'>;

/**
 * The typed episode number: a number, or null when blank or not a finite
 * number.
 */
export function parseEpisodeNumber(raw: string): number | null {
	const trimmed = raw.trim();
	const n = trimmed === '' ? null : Number(trimmed);
	return Number.isFinite(n) ? n : null;
}

/** Why the typed episode number cannot be saved; null when it is blank or a whole number. */
export function episodeNumberError(raw: string): string | null {
	const trimmed = raw.trim();
	return trimmed === '' || /^\d+$/.test(trimmed) ? null : 'Enter a whole number, or clear the field';
}

/**
 * The episode-number edit a title table sends: a number sets it by hand; a cleared field hands the
 * episode back to the automatic placement instead of recording an empty manual claim.
 */
export function episodeEdit(episode: number | null): TrackEdit {
	return episode === null ? { revert_fields: ['episode_number'] } : { episode_number: episode };
}

/**
 * The trimmed custom filename; blank hands the name back to the automatic sources (a disc database's
 * filename, else the template's) instead of recording an empty manual claim.
 */
export function trackFilenameBody(raw: string): TrackEdit {
	const name = raw.trim();
	return name ? { custom_filename: name } : { revert_fields: ['custom_filename'] };
}

/** The episode number (null when blank or not a number) and the trimmed episode name (null when blank). */
export function trackEpisodeBody(f: EpisodeFields): TrackEdit {
	return { episode_number: parseEpisodeNumber(f.episodeNumber), episode_name: f.episodeName.trim() || null };
}

interface EpisodeFields {
	episodeNumber: string;
	episodeName: string;
}

interface TitleFields {
	title: string;
	year: string;
	type: 'movie' | 'series';
	posterUrl: string;
	edition?: string;
}

/**
 * What the title editor's Apply sends: the title edit, with the episode when `episode` is given (the fields of
 * a series track that were changed). With a blank title it is the episode alone, so an untitled track keeps
 * taking the job's title and year; null when that leaves nothing to send.
 */
export function trackApplyBody(title: TitleFields, episode: EpisodeFields | null): TrackEdit | null {
	const episodeBody = episode ? trackEpisodeBody(episode) : null;
	if (!title.title.trim()) return episodeBody;
	return { ...trackTitleBody(title), ...episodeBody };
}

/**
 * The trimmed title; the year as a number, `undefined` when blank or not a
 * number; role `episode` for Series and `main` for Movie; the trimmed poster,
 * `undefined` when blank; the trimmed edition, null when blank so a stored one
 * is cleared, and left out when none is given, so the stored one stays.
 */
export function trackTitleBody(f: TitleFields): TrackEdit {
	const yr = f.year.trim() ? Number(f.year.trim()) : undefined;
	const role = f.type === 'series' ? 'episode' : 'main';
	return {
		title: f.title.trim(),
		year: Number.isFinite(yr) ? yr : undefined,
		role,
		poster_url: f.posterUrl.trim() || undefined,
		...(f.edition !== undefined && { edition: f.edition.trim() || null })
	};
}
