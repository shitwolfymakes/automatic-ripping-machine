// The tags a music session can write into each encoded track, the cover
// sizes it can embed, the cover file size limits it can set and how many
// genres it can write, with the labels the session builder shows. The values
// are the backend's MusicTagField, MusicCoverSize, MusicCoverMaxSize and
// MusicGenreLimit: a Record over any of them fails to compile when the
// backend adds one without a label here.
import type { MusicCoverMaxSize, MusicCoverSize, MusicGenreLimit, MusicTagField } from '$lib/types/api.gen';

const LABELS: Record<MusicTagField, string> = {
	artist: 'Artist',
	album_artist: 'Album artist',
	album: 'Album',
	title: 'Track title',
	track_number: 'Track number',
	track_total: 'Track total',
	disc_number: 'Disc number',
	year: 'Year',
	genre: 'Genre',
	musicbrainz_release_id: 'MusicBrainz release ID',
	cover: 'Cover art'
};

/** Every tag, in the backend's order, with its label. */
export const MUSIC_TAG_OPTIONS: readonly { value: MusicTagField; label: string }[] = (
	Object.keys(LABELS) as MusicTagField[]
).map((value) => ({ value, label: LABELS[value] }));

/** Every tag switched on: what a new music session writes. */
export const ALL_MUSIC_TAGS: readonly MusicTagField[] = MUSIC_TAG_OPTIONS.map((o) => o.value);

const COVER_SIZE_LABELS: Record<MusicCoverSize, string> = {
	'250': '250 px',
	'500': '500 px',
	'1200': '1200 px',
	source: 'Original upload'
};

/** Every cover size, smallest first, with its label. */
export const COVER_SIZE_OPTIONS: readonly { value: MusicCoverSize; label: string }[] = (
	Object.keys(COVER_SIZE_LABELS) as MusicCoverSize[]
).map((value) => ({ value, label: COVER_SIZE_LABELS[value] }));

/** What a new music session embeds: the size ARM used before it was a choice. */
export const DEFAULT_COVER_SIZE: MusicCoverSize = '500';

const COVER_MAX_SIZE_LABELS: Record<MusicCoverMaxSize, string> = {
	'500kb': '500 KB',
	'1mb': '1 MB',
	'2mb': '2 MB',
	'5mb': '5 MB',
	'10mb': '10 MB',
	unlimited: 'Unlimited'
};

/** Every cover file size limit, smallest first, with its label. */
export const COVER_MAX_SIZE_OPTIONS: readonly { value: MusicCoverMaxSize; label: string }[] = (
	Object.keys(COVER_MAX_SIZE_LABELS) as MusicCoverMaxSize[]
).map((value) => ({ value, label: COVER_MAX_SIZE_LABELS[value] }));

/** A new music session's limit: the one every cover fetch had before it was a choice. */
export const DEFAULT_COVER_MAX_SIZE: MusicCoverMaxSize = '2mb';

const GENRE_LIMIT_LABELS: Record<MusicGenreLimit, string> = {
	'1': '1',
	'2': '2',
	'3': '3',
	'4': '4',
	'5': '5',
	'6': '6',
	'7': '7',
	'8': '8',
	'9': '9',
	'10': '10',
	unlimited: 'Unlimited'
};

/** Every genre count, fewest first, then every genre, with its label. */
export const GENRE_LIMIT_OPTIONS: readonly { value: MusicGenreLimit; label: string }[] = (
	Object.keys(GENRE_LIMIT_LABELS) as MusicGenreLimit[]
).map((value) => ({ value, label: GENRE_LIMIT_LABELS[value] }));

/** A new music session's genre count: the one the genre tag held before it was a choice. */
export const DEFAULT_GENRE_LIMIT: MusicGenreLimit = '5';

/** A new music session's Minimal genre usage, in percent: Picard's default. */
export const DEFAULT_GENRE_MIN_USAGE = 90;

/** The Minimal genre usage steps the builder offers, in percent. */
const GENRE_MIN_USAGE_STEPS: readonly number[] = Array.from({ length: 21 }, (_, i) => i * 5);

/**
 * Every Minimal genre usage step, lowest first, with its label, and `current`
 * among them when it isn't a step (a value set outside the builder), so the
 * select can still show it.
 */
export function genreMinUsageOptions(current: number): { value: number; label: string }[] {
	const values = GENRE_MIN_USAGE_STEPS.includes(current)
		? GENRE_MIN_USAGE_STEPS
		: [...GENRE_MIN_USAGE_STEPS, current].sort((a, b) => a - b);
	return values.map((value) => ({ value, label: `${value}%` }));
}
