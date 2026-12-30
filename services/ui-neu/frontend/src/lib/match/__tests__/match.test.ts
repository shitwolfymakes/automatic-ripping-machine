import { describe, it, expect } from 'vitest';
import type { ProviderRecordView } from '$lib/types/api.gen';
import {
	candidateFacts,
	candidateKey,
	candidateSubtitle,
	detailsId,
	formatVotes,
	formatYears,
	isSeriesKind,
	kindLabel,
	mergeCandidate,
	resultsHeading
} from '../match';

const cand = (o: Partial<ProviderRecordView> = {}): ProviderRecordView => ({ title: 'K', kind: 'tv', ...o });

describe('match utils', () => {
	it('isSeriesKind', () => {
		expect([isSeriesKind('tv'), isSeriesKind('series'), isSeriesKind('movie')]).toEqual([true, true, false]);
	});

	it('formatYears', () => {
		expect(formatYears(1974, 1975, 'tv')).toBe('1974-1975');
		expect(formatYears(1974, 1974, 'tv')).toBe('1974');
		expect(formatYears(2005, null, 'tv')).toBe('2005');
		expect(formatYears(1972, 1999, 'movie')).toBe('1972');
		expect(formatYears(null, 1975, 'tv')).toBe('');
	});

	it('kindLabel', () => {
		expect(kindLabel('tv')).toBe('TV Series');
		expect(kindLabel('series')).toBe('TV Series');
		expect(kindLabel('movie')).toBe('Movie');
	});

	it('formatVotes', () => {
		expect(formatVotes(1)).toBe('1 vote');
		expect(formatVotes(950)).toBe('950 votes');
		expect(formatVotes(9812)).toBe('9.8K votes');
		expect(formatVotes(12000)).toBe('12K votes');
		expect(formatVotes(1_250_000)).toBe('1.3M votes');
	});

	it('detailsId picks the provider-native id', () => {
		const ids = { imdb: 'tt1', tmdb: '5', tvdb: '9', tvmaze: '7' };
		expect(detailsId(cand({ provider: 'tmdb', external_ids: ids }))).toBe('5');
		expect(detailsId(cand({ provider: 'omdb', external_ids: ids }))).toBe('tt1');
		expect(detailsId(cand({ provider: 'omdb', provider_id: 'tt2' }))).toBeNull();
		expect(detailsId(cand({ provider: 'arm_server', external_ids: ids }))).toBeNull();
		expect(detailsId(cand({ provider: 'unknown', external_ids: ids }))).toBeNull();
		expect(detailsId(cand({ provider: 'tvmaze', external_ids: ids }))).toBe('7');
		expect(detailsId(cand({ provider: 'tvdb', external_ids: ids }))).toBe('9');
		expect(detailsId(cand({ provider: null, external_ids: ids }))).toBeNull();
		expect(detailsId(cand({ provider: 'tvdb' }))).toBeNull();
	});

	it('candidateKey is stable per provider and id', () => {
		expect(candidateKey(cand({ provider: 'tvmaze', external_ids: { tvmaze: '7' } }))).toBe('tvmaze:7');
		expect(candidateKey(cand({ provider: null, title: 'X', year: 1999 }))).toBe(':X:1999');
	});

	it('mergeCandidate prefers detail values and keeps row values the detail lacks', () => {
		const row = cand({
			poster_url: 'row.jpg',
			external_ids: { imdb: 'tt1', tvmaze: '7' },
			extension: {
				kind: 'video',
				facts: { genres: ['Horror'], cast: [], creators: [], rating: 8, rating_source: 'tvmaze' }
			}
		});
		const detail = cand({
			poster_url: null,
			external_ids: { tvdb: '9' },
			extension: { kind: 'video', facts: { genres: [], cast: ['Darren McGavin'], creators: [], episode_count: 20 } }
		});
		const m = mergeCandidate(row, detail);
		expect(m.poster_url).toBe('row.jpg');
		expect(m.external_ids).toMatchObject({ imdb: 'tt1', tvmaze: '7', tvdb: '9' });
		expect(candidateFacts(m)).toMatchObject({
			genres: ['Horror'],
			cast: ['Darren McGavin'],
			rating: 8,
			rating_source: 'tvmaze',
			episode_count: 20
		});
	});
});

describe('mergeCandidate extensions', () => {
	it('keeps a music row its release', () => {
		const release = { release_type: 'Album', track_count: 9 };
		const row = cand({ kind: 'music', extension: { kind: 'music', release } });
		expect(mergeCandidate(row, cand({ kind: 'music' })).extension).toEqual({ kind: 'music', release });
	});

	it("takes a music detail's release over the row's", () => {
		const row = cand({ kind: 'music', extension: { kind: 'music', release: { track_count: 9 } } });
		const detail = cand({ kind: 'music', extension: { kind: 'music', release: { track_count: 10 } } });
		expect(mergeCandidate(row, detail).extension).toEqual({ kind: 'music', release: { track_count: 10 } });
	});

	it('leaves a row and detail with no extension without one', () => {
		expect(mergeCandidate(cand({}), cand({})).extension).toBeUndefined();
	});

	it("lays a detail's overview over the row's", () => {
		expect(mergeCandidate(cand({ overview: 'Row.' }), cand({ overview: 'Detail.' })).overview).toBe('Detail.');
		expect(mergeCandidate(cand({ overview: 'Row.' }), cand({ overview: null })).overview).toBe('Row.');
	});
});

describe('candidateFacts', () => {
	it("gives a film or show result's facts", () => {
		const facts = { genres: ['Horror'], cast: [], creators: [] };
		expect(candidateFacts(cand({ extension: { kind: 'video', facts } }))).toEqual(facts);
	});

	it('gives none for a video result without facts, a music result or a result with no extension', () => {
		expect(candidateFacts(cand({ extension: { kind: 'video' } }))).toBeNull();
		expect(candidateFacts(cand({ kind: 'music', extension: { kind: 'music', release: {} } }))).toBeNull();
		expect(candidateFacts(cand({}))).toBeNull();
	});
});

describe('candidateSubtitle', () => {
	it('joins the year and kind of a movie', () => {
		expect(candidateSubtitle(cand({ kind: 'movie', year: 1999 }))).toBe('1999 | Movie');
	});

	it('shows the span of a finished series', () => {
		const c = cand({
			year: 1974,
			extension: { kind: 'video', facts: { genres: [], cast: [], creators: [], end_year: 1975 } }
		});
		expect(candidateSubtitle(c)).toBe('1974-1975 | TV Series');
	});

	it('leaves out the years when there is no year', () => {
		expect(candidateSubtitle(cand({ kind: 'movie' }))).toBe('Movie');
	});

	it('adds an extra part at the end', () => {
		expect(candidateSubtitle(cand({ year: 2005 }), '20 episodes')).toBe('2005 | TV Series | 20 episodes');
	});

	it('leaves out an empty extra part', () => {
		expect(candidateSubtitle(cand({ year: 2005 }), '')).toBe('2005 | TV Series');
	});
});

describe('resultsHeading', () => {
	it('counts the results and names the year and the provider only when known', () => {
		expect(resultsHeading(2, 'Kolchak', '1974', 'TVmaze')).toBe('2 results for Kolchak (1974) on TVmaze');
		expect(resultsHeading(1, 'Kolchak', '', null)).toBe('1 result for Kolchak');
		expect(resultsHeading(0, 'x', null, undefined)).toBe('0 results for x');
	});
});
