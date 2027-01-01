import { describe, expect, it } from 'vitest';
import { fillRestForm, previewForm, rerunRequest, type RerunForm } from '../rerun-form';

const BARE: RerunForm = { source: 'tvmaze', season: null, disc: null, tolerance: null };

describe('rerunRequest', () => {
	it('sends only the source and apply for a bare form', () => {
		expect(rerunRequest(BARE, true)).toEqual({ source: 'tvmaze', apply: true });
		expect(rerunRequest(BARE, false)).toEqual({ source: 'tvmaze', apply: false });
	});

	it('asks to scan every season, with no season, for a season of scan', () => {
		expect(rerunRequest({ ...BARE, season: 'scan' }, false)).toEqual({
			source: 'tvmaze',
			apply: false,
			scan_seasons: true
		});
	});

	it('sends a numeric season, 0 included', () => {
		expect(rerunRequest({ ...BARE, season: 3 }, true)).toEqual({ source: 'tvmaze', apply: true, season: 3 });
		expect(rerunRequest({ ...BARE, season: 0 }, true)).toEqual({ source: 'tvmaze', apply: true, season: 0 });
	});

	it('sends a disc, 0 included', () => {
		expect(rerunRequest({ ...BARE, disc: 2 }, true)).toEqual({ source: 'tvmaze', apply: true, disc_number: 2 });
		expect(rerunRequest({ ...BARE, disc: 0 }, true)).toEqual({ source: 'tvmaze', apply: true, disc_number: 0 });
	});

	it('sends a tolerance, 0 included', () => {
		expect(rerunRequest({ ...BARE, tolerance: 5 }, true)).toEqual({ source: 'tvmaze', apply: true, tolerance: 5 });
		expect(rerunRequest({ ...BARE, tolerance: 0 }, true)).toEqual({ source: 'tvmaze', apply: true, tolerance: 0 });
	});

	it('sends every field the operator set', () => {
		expect(rerunRequest({ source: 'tvdb', season: 2, disc: 1, tolerance: 4 }, false)).toEqual({
			source: 'tvdb',
			apply: false,
			season: 2,
			disc_number: 1,
			tolerance: 4
		});
	});
});

const NO_JOB = { season: null, disc_number: null };

describe('previewForm', () => {
	it('takes the guessed season over the job, 0 included', () => {
		expect(previewForm('tvdb', 2, { season: 5, disc_number: null }).season).toBe(2);
		expect(previewForm('tvdb', 0, { season: 5, disc_number: null }).season).toBe(0);
	});

	it('falls back to the job season, then to null', () => {
		expect(previewForm('tvdb', null, { season: 5, disc_number: null }).season).toBe(5);
		expect(previewForm('tvdb', null, NO_JOB).season).toBeNull();
	});

	it('builds the whole form for the source with the job disc and no tolerance', () => {
		expect(previewForm('tvdb', 2, { season: 5, disc_number: 3 })).toEqual({
			source: 'tvdb',
			season: 2,
			disc: 3,
			tolerance: null
		});
		expect(previewForm('tmdb', null, NO_JOB)).toEqual({ source: 'tmdb', season: null, disc: null, tolerance: null });
	});
});

describe('fillRestForm', () => {
	it("uses the job's season over the rows'", () => {
		const rows = [{ handSet: true, season: 4 }];
		expect(fillRestForm('tvdb', { season: 1, disc_number: null }, rows)).toEqual({
			source: 'tvdb',
			season: 1,
			disc: null,
			tolerance: null
		});
	});

	it('uses the one season every hand-set row shares', () => {
		const rows = [
			{ handSet: true, season: 2 },
			{ handSet: true, season: 2 }
		];
		expect(fillRestForm('tmdb', NO_JOB, rows).season).toBe(2);
	});

	it('sends no season when hand-set rows disagree', () => {
		const rows = [
			{ handSet: true, season: 2 },
			{ handSet: true, season: 3 }
		];
		expect(fillRestForm('tmdb', NO_JOB, rows).season).toBeNull();
	});

	it('sends no season when hand-set rows have none', () => {
		expect(fillRestForm('tmdb', NO_JOB, [{ handSet: true, season: null }]).season).toBeNull();
	});

	it('sends no season when no row is hand-set', () => {
		expect(fillRestForm('tmdb', NO_JOB, []).season).toBeNull();
	});

	it('ignores rows that are not hand-set', () => {
		const rows = [
			{ handSet: true, season: 2 },
			{ handSet: false, season: 7 }
		];
		expect(fillRestForm('tmdb', NO_JOB, rows).season).toBe(2);
	});

	it("carries the job's disc, or none", () => {
		expect(fillRestForm('tvmaze', { season: 1, disc_number: 2 }, [])).toEqual({
			source: 'tvmaze',
			season: 1,
			disc: 2,
			tolerance: null
		});
		expect(fillRestForm('tvmaze', { season: 1, disc_number: null }, []).disc).toBeNull();
	});
});
