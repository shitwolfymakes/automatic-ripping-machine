import { describe, it, expect } from 'vitest';
import { readJobMetadata } from '../metadata';

describe('readJobMetadata', () => {
	it('returns empty object fields for an empty blob', () => {
		expect(readJobMetadata({})).toEqual({});
	});

	it('returns empty for null/undefined without throwing', () => {
		expect(readJobMetadata(null)).toEqual({});
		expect(readJobMetadata(undefined)).toEqual({});
	});

	it('reads well-formed known scalars from typed sections', () => {
		const md = {
			identity: { provider: 'tmdb', external_ids: { imdb: 'tt1234567', tmdb: '603', tvdb: '81189' } },
			music: { artist: 'The Beatles', album: 'Abbey Road' }
		};
		expect(readJobMetadata(md, { media_type: 'tv' } as never)).toEqual({
			external_ids: { imdb: 'tt1234567', tmdb: '603', tvdb: '81189' },
			imdb_id: 'tt1234567',
			video_type: 'series',
			artist: 'The Beatles',
			album: 'Abbey Road'
		});
	});

	it('coerces a numeric id to a string and keeps any provider key', () => {
		expect(readJobMetadata({ identity: { provider: 'tmdb', external_ids: { tmdb: 603, newprov: 'x' } } })).toEqual({
			external_ids: { tmdb: '603', newprov: 'x' }
		});
	});

	it('ignores malformed (non-scalar) known keys', () => {
		expect(
			readJobMetadata({
				identity: { provider: 'tmdb', external_ids: { imdb: { nested: 1 } } }
			})
		).toEqual({});
	});

	it('derives titleCount from scan_result.titles length', () => {
		expect(readJobMetadata({ scan_result: { titles: [{ index: 0 }, { index: 1 }] } })).toEqual({ titleCount: 2 });
	});

	it('omits titleCount when scan_result has no titles array', () => {
		expect(readJobMetadata({ scan_result: { raw: {} } })).toEqual({});
	});
});

describe('readJobMetadata — pending_session_id', () => {
	it('reads pending_session_id from the job column', () => {
		expect(readJobMetadata({}, { season: null, pending_session_id: 'sess_01ABC' } as never).pending_session_id).toBe(
			'sess_01ABC'
		);
	});
	it('omits pending_session_id when absent', () => {
		expect(readJobMetadata({}).pending_session_id).toBeUndefined();
	});
});

describe('readJobMetadata typed sections', () => {
	it('reads external ids / video_type / music from the typed sections', () => {
		const out = readJobMetadata(
			{
				identity: { provider: 'tmdb', external_ids: { imdb: 'tt0371746', tmdb: '1726' } },
				music: { artist: 'The Beatles', album: 'Abbey Road' }
			},
			{ media_type: 'movie' } as never
		);
		expect(out.imdb_id).toBe('tt0371746');
		expect(out.external_ids?.tmdb).toBe('1726');
		expect(out.video_type).toBe('movie');
		expect(out.artist).toBe('The Beatles');
		expect(out.album).toBe('Abbey Road');
	});

	it('reads season and pending_session_id only from the job columns', () => {
		const out = readJobMetadata({}, { season: 3, pending_session_id: 'ses_col' } as never);
		expect(out.season).toBe('03');
		expect(out.pending_session_id).toBe('ses_col');
	});
});

describe('readJobMetadata — video_type falls back to job.media_type', () => {
	it('maps media_type "tv" to "series" from the column', () => {
		const out = readJobMetadata({}, { media_type: 'tv' } as never);
		expect(out.video_type).toBe('series');
	});

	it('uses media_type as-is for movie/music/data', () => {
		expect(readJobMetadata({}, { media_type: 'movie' } as never).video_type).toBe('movie');
		expect(readJobMetadata({}, { media_type: 'music' } as never).video_type).toBe('music');
		expect(readJobMetadata({}, { media_type: 'data' } as never).video_type).toBe('data');
	});

	it('ignores provider_raw entirely', () => {
		const md = {
			provider_raw: {
				arm_server: { video_type: 'movie', multi_title: true, source_type: 'iso' },
				legacy: { video_type: 'series', multi_title: true, source_type: 'dvd' }
			}
		};
		const out = readJobMetadata(md, { media_type: null, season: null, pending_session_id: null });
		expect(out).toEqual({});
		expect(out).not.toHaveProperty('video_type');
		expect(out).not.toHaveProperty('multi_title');
		expect(out).not.toHaveProperty('source_type');
	});

	it('omits video_type without a media type', () => {
		expect(readJobMetadata({}, { media_type: null } as never).video_type).toBeUndefined();
		expect(readJobMetadata({}).video_type).toBeUndefined();
	});
});

describe('readJobMetadata: rip_method_overridden', () => {
	it('is set only when the operator set how the disc rips', () => {
		expect(readJobMetadata({ flags: { rip_method_overridden: true } })).toEqual({ rip_method_overridden: true });
		expect(readJobMetadata({ flags: { rip_method_overridden: false } })).toEqual({});
	});
});

describe('readJobMetadata: versions_overridden', () => {
	it('is set when the operator chose the versions on the card', () => {
		expect(readJobMetadata({ flags: { versions_overridden: true } }).versions_overridden).toBe(true);
	});

	it('is absent when the flag is unset or not true', () => {
		expect(readJobMetadata({ flags: { versions_overridden: false } })).toEqual({});
		expect(readJobMetadata({ flags: { blocked_miss: true } })).toEqual({});
		expect(readJobMetadata({})).toEqual({});
	});
});
