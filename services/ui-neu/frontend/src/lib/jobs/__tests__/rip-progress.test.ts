import { describe, expect, it } from 'vitest';
import { isVideoDisc, railRipProgress, ripProgressFromTracks, showsRipRow } from '../rip-progress';

describe('ripProgressFromTracks', () => {
	it('counts done, failed and total and finds the current track', () => {
		const summary = ripProgressFromTracks([
			{ id: 't3', index: 3, status: 'queued' },
			{ id: 't1', index: 1, status: 'done' },
			{ id: 't4', index: 4, status: 'failed' },
			{ id: 't2', index: 2, status: 'in_progress' }
		]);
		expect(summary).toEqual({
			tracks_total: 4,
			tracks_done: 1,
			tracks_failed: 1,
			current_track_id: 't2',
			current_track_index: 2
		});
	});

	it('leaves skipped tracks out of the total and the ordinals', () => {
		const summary = ripProgressFromTracks([
			{ id: 't1', index: 1, status: 'skipped' },
			{ id: 't2', index: 2, status: 'done' },
			{ id: 't3', index: 3, status: 'in_progress' }
		]);
		expect(summary).toEqual({
			tracks_total: 2,
			tracks_done: 1,
			tracks_failed: 0,
			current_track_id: 't3',
			current_track_index: 2
		});
	});

	it('has no current track when none is in progress', () => {
		const summary = ripProgressFromTracks([{ id: 't1', index: 1, status: 'done' }]);
		expect(summary.current_track_id).toBeNull();
		expect(summary.current_track_index).toBeNull();
	});

	it('an empty list is all zeros', () => {
		expect(ripProgressFromTracks([])).toEqual({
			tracks_total: 0,
			tracks_done: 0,
			tracks_failed: 0,
			current_track_id: null,
			current_track_index: null
		});
	});
});

describe('railRipProgress', () => {
	const tracks = [
		{ id: 't1', index: 1, status: 'done' as const },
		{ id: 't2', index: 2, status: 'in_progress' as const }
	];
	const sent = ripProgressFromTracks([{ id: 'x', index: 1, status: 'done' }]);

	it('derives the summary from the tracks while ripping with none sent', () => {
		expect(railRipProgress({ status: 'ripping', rip_progress: null }, tracks)).toEqual(ripProgressFromTracks(tracks));
	});

	it('keeps the sent summary while ripping', () => {
		expect(railRipProgress({ status: 'ripping', rip_progress: sent }, tracks)).toBe(sent);
	});

	it('passes the job value through for any other status', () => {
		expect(railRipProgress({ status: 'failed', rip_progress: null }, tracks)).toBeNull();
		expect(railRipProgress({ status: 'failed' }, tracks)).toBeNull();
		expect(railRipProgress({ status: 'abandoned', rip_progress: sent }, tracks)).toBe(sent);
	});
});

describe('isVideoDisc', () => {
	it('is true for a DVD or Blu-ray only', () => {
		expect(isVideoDisc({ disc_type: 'dvd' })).toBe(true);
		expect(isVideoDisc({ disc_type: 'bluray' })).toBe(true);
		expect(isVideoDisc({ disc_type: 'cd' })).toBe(false);
		expect(isVideoDisc({ disc_type: 'data' })).toBe(false);
	});
});

describe('showsRipRow', () => {
	const bluray = { status: 'ripping', disc_type: 'bluray' } as const;
	const cd = { status: 'ripping', disc_type: 'cd' } as const;
	const active = { id: 't1', status: 'in_progress' } as const;

	it('needs a ripping job and an in-progress track', () => {
		expect(showsRipRow({ ...bluray, status: 'ripped' }, active, 't1')).toBe(false);
		expect(showsRipRow(bluray, { id: 't1', status: 'done' }, 't1')).toBe(false);
		expect(showsRipRow(bluray, { id: 't1', status: 'failed' }, 't1')).toBe(false);
	});

	it('follows the track the latest report names', () => {
		expect(showsRipRow(cd, active, 't1')).toBe(true);
		expect(showsRipRow(cd, active, 't2')).toBe(false);
	});

	it('before any report, only a video disc shows its in-progress title', () => {
		expect(showsRipRow(bluray, active, null)).toBe(true);
		expect(showsRipRow(cd, active, null)).toBe(false);
	});
});
