import { describe, expect, it } from 'vitest';
import type { LiveSample } from '$lib/live/feeds';
import {
	currentRipSample,
	isMakemkvRipDisc,
	jobRipFallback,
	railRipProgress,
	ripProgressFromTracks,
	showsRipRow
} from '../rip-progress';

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

	it.each(['skipped', 'cancelled'] as const)('leaves %s tracks out of the total and the ordinals', (status) => {
		const summary = ripProgressFromTracks([
			{ id: 't1', index: 1, status },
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

	it('counts unticked tracks that the rip still writes (mkv all): only skipped ones are left out', () => {
		// Real tracks carry `excluded`; the count ignores it and leaves out only skipped tracks.
		const tracks = [
			{ id: 't0', index: 0, status: 'queued' as const, excluded: false },
			{ id: 't1', index: 1, status: 'done' as const, excluded: true },
			{ id: 't2', index: 2, status: 'in_progress' as const, excluded: true },
			{ id: 't3', index: 3, status: 'queued' as const, excluded: true }
		];
		const summary = ripProgressFromTracks(tracks);
		expect(summary.tracks_total).toBe(4);
		expect(summary.tracks_done).toBe(1);
		expect(summary.current_track_id).toBe('t2');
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

describe('isMakemkvRipDisc', () => {
	it('is true for a DVD or Blu-ray only', () => {
		expect(isMakemkvRipDisc({ disc_type: 'dvd' })).toBe(true);
		expect(isMakemkvRipDisc({ disc_type: 'bluray' })).toBe(true);
		expect(isMakemkvRipDisc({ disc_type: 'cd' })).toBe(false);
		expect(isMakemkvRipDisc({ disc_type: 'data' })).toBe(false);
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

function ripSample(attempts: number | null | undefined): LiveSample {
	return {
		pct: 40,
		etaSeconds: null,
		fps: null,
		avgFps: null,
		pass: null,
		bytesDone: null,
		bytesTotal: null,
		rateBps: null,
		trackId: 't1',
		attempts
	};
}

describe('currentRipSample', () => {
	it('is null with no report', () => {
		expect(currentRipSample(null, 1)).toBeNull();
	});

	it('is null for a report naming no attempt', () => {
		expect(currentRipSample(ripSample(null), 1)).toBeNull();
		expect(currentRipSample(ripSample(undefined), 1)).toBeNull();
	});

	it('is null for a report from an earlier attempt', () => {
		expect(currentRipSample(ripSample(1), 2)).toBeNull();
	});

	it('takes a report from the current attempt', () => {
		const live = ripSample(2);
		expect(currentRipSample(live, 2)).toEqual({ live, attempts: 2 });
	});

	it('takes a report from a later attempt, keyed by the attempt it names', () => {
		const live = ripSample(3);
		expect(currentRipSample(live, 2)).toEqual({ live, attempts: 3 });
	});
});

describe('jobRipFallback', () => {
	const sample = (trackId: string | null): LiveSample => ({
		pct: 30,
		etaSeconds: null,
		fps: null,
		avgFps: null,
		pass: null,
		bytesDone: null,
		bytesTotal: null,
		rateBps: null,
		trackId
	});

	it('is the job-level sample naming the track on a rip that never sent per-track figures', () => {
		const job = sample('trk_1');
		expect(jobRipFallback(job, false, 'trk_1')).toBe(job);
	});

	it('is null once the job has sent per-track figures (a title rip between titles)', () => {
		expect(jobRipFallback(sample('trk_1'), true, 'trk_1')).toBeNull();
	});

	it('is null when the job-level report names another track, or there is none', () => {
		expect(jobRipFallback(sample('trk_2'), false, 'trk_1')).toBeNull();
		expect(jobRipFallback(null, false, 'trk_1')).toBeNull();
	});
});
