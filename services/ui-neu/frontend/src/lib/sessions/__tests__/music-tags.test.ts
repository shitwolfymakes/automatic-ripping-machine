import { describe, it, expect } from 'vitest';
import {
	ALL_MUSIC_TAGS,
	COVER_MAX_SIZE_OPTIONS,
	COVER_SIZE_OPTIONS,
	DEFAULT_COVER_MAX_SIZE,
	DEFAULT_COVER_SIZE,
	DEFAULT_GENRE_LIMIT,
	DEFAULT_GENRE_MIN_USAGE,
	GENRE_LIMIT_OPTIONS,
	genreMinUsageOptions,
	MUSIC_TAG_OPTIONS
} from '../music-tags';

describe('MUSIC_TAG_OPTIONS', () => {
	it("lists every tag once, in the backend's order, then the cover", () => {
		expect(ALL_MUSIC_TAGS).toEqual([
			'artist',
			'album_artist',
			'album',
			'title',
			'track_number',
			'track_total',
			'disc_number',
			'year',
			'genre',
			'musicbrainz_release_id',
			'cover'
		]);
	});

	it('labels each tag', () => {
		expect(MUSIC_TAG_OPTIONS.find((o) => o.value === 'musicbrainz_release_id')?.label).toBe('MusicBrainz release ID');
		expect(MUSIC_TAG_OPTIONS.find((o) => o.value === 'genre')?.label).toBe('Genre');
		expect(MUSIC_TAG_OPTIONS.every((o) => o.label.length > 0)).toBe(true);
	});
});

describe('COVER_SIZE_OPTIONS', () => {
	it('lists the sizes smallest first, then the original upload', () => {
		expect(COVER_SIZE_OPTIONS).toEqual([
			{ value: '250', label: '250 px' },
			{ value: '500', label: '500 px' },
			{ value: '1200', label: '1200 px' },
			{ value: 'source', label: 'Original upload' }
		]);
	});

	it('starts a new session at 500 px, the size used before it was a choice', () => {
		expect(DEFAULT_COVER_SIZE).toBe('500');
	});
});

describe('COVER_MAX_SIZE_OPTIONS', () => {
	it('lists the limits smallest first, then no limit', () => {
		expect(COVER_MAX_SIZE_OPTIONS).toEqual([
			{ value: '500kb', label: '500 KB' },
			{ value: '1mb', label: '1 MB' },
			{ value: '2mb', label: '2 MB' },
			{ value: '5mb', label: '5 MB' },
			{ value: '10mb', label: '10 MB' },
			{ value: 'unlimited', label: 'Unlimited' }
		]);
	});

	it('starts a new session at 2 MB, the limit every cover had before it was a choice', () => {
		expect(DEFAULT_COVER_MAX_SIZE).toBe('2mb');
	});
});

describe('GENRE_LIMIT_OPTIONS', () => {
	it('lists 1 to 10 genres, then every genre', () => {
		expect(GENRE_LIMIT_OPTIONS.map((o) => o.value)).toEqual([
			'1',
			'2',
			'3',
			'4',
			'5',
			'6',
			'7',
			'8',
			'9',
			'10',
			'unlimited'
		]);
		expect(GENRE_LIMIT_OPTIONS.at(-1)).toEqual({ value: 'unlimited', label: 'Unlimited' });
		expect(GENRE_LIMIT_OPTIONS[0]).toEqual({ value: '1', label: '1' });
	});

	it('starts a new session at 5, the count the genre tag held before it was a choice', () => {
		expect(DEFAULT_GENRE_LIMIT).toBe('5');
	});
});

describe('genreMinUsageOptions', () => {
	it('lists 0% to 100% in steps of 5', () => {
		const options = genreMinUsageOptions(90);
		expect(options.map((o) => o.value)).toEqual(Array.from({ length: 21 }, (_, i) => i * 5));
		expect(options[18]).toEqual({ value: 90, label: '90%' });
	});

	it('adds a value that is not a step, in its place', () => {
		const values = genreMinUsageOptions(73).map((o) => o.value);
		expect(values).toHaveLength(22);
		expect(values.slice(14, 17)).toEqual([70, 73, 75]);
	});

	it("starts a new session at 90%, Picard's default", () => {
		expect(DEFAULT_GENRE_MIN_USAGE).toBe(90);
	});
});
