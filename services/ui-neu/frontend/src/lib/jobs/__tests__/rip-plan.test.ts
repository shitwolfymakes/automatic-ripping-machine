import { describe, it, expect } from 'vitest';
import { createTrack } from '$lib/__fixtures__/job';
import { ripPlanSummary, ripPlanWarning, rowRipState, tickMeaning, tickTitle, type RipPlanSummary } from '../rip-plan';
import type { TrackStatus } from '$lib/types/api.gen';

type Job = Parameters<typeof tickMeaning>[1];

const GB = 1024 ** 3;
/** A job before Start: its method picks the invocation from the ticks, none is recorded yet. */
const job = (rip_method: Job['rip_method'], status: Job['status'] = 'awaiting_review'): Job => ({
	rip_method,
	rip_invocation: null,
	status
});
/** A job Start froze to `rip_invocation`. */
const ran = (rip_invocation: Job['rip_invocation'], status: Job['status'] = 'ripping'): Job => ({
	rip_method: 'auto',
	rip_invocation,
	status
});

describe('tickMeaning', () => {
	it.each([
		['per_title', 'awaiting_review', 'queued', 'rip-and-transcode'],
		['per_title', 'created', 'queued', 'rip-and-transcode'],
		['auto', 'awaiting_review', 'queued', 'rip-and-transcode'],
		['mkv_all', 'awaiting_review', 'queued', 'transcode-only'],
		[null, 'awaiting_review', 'queued', 'transcode-only'],
		['per_title', 'ripping', 'queued', 'transcode-only'],
		['auto', 'ripped', 'done', 'transcode-only'],
		['per_title', 'awaiting_review', 'skipped', 'not-ripped'],
		['per_title', 'ripping', 'cancelled', 'not-ripped']
	] as const)('method %s, job %s, track %s is %s', (method, status, trackStatus, expected) => {
		expect(tickMeaning({ status: trackStatus }, job(method, status))).toBe(expected);
	});

	it.each([
		['per_title', 'queued', 'transcode-only'],
		['mkv_all', 'done', 'transcode-only'],
		['per_title', 'skipped', 'not-ripped'],
		['mkv_all', 'skipped', 'not-ripped'],
		['mkv_all', 'cancelled', 'not-ripped']
	] as const)('after Start froze %s, track %s is %s', (invocation, trackStatus, expected) => {
		expect(tickMeaning({ status: trackStatus }, ran(invocation))).toBe(expected);
	});

	it('is frozen once Start records the invocation, even before the status moves on', () => {
		expect(tickMeaning({ status: 'queued' }, ran('per_title', 'awaiting_review'))).toBe('transcode-only');
	});
});

describe('tickTitle', () => {
	it('words each meaning', () => {
		expect(tickTitle('rip-and-transcode')).toBe('Rip and transcode this title');
		expect(tickTitle('transcode-only')).toBe('Include this title in the transcode');
		expect(tickTitle('not-ripped')).toBe('Not ripped: it was unticked or cancelled before it was read');
	});
});

function tracks(sizes: (number | null)[], ticked: boolean[]) {
	return sizes.map((size, i) =>
		createTrack({ id: `t${i}`, index: i, expected_size_bytes: size, excluded: !ticked[i] })
	);
}

describe('ripPlanSummary', () => {
	it('is null without tracks', () => {
		expect(ripPlanSummary([], job('mkv_all'))).toBeNull();
	});

	it.each(['audio_track', 'data_dump', 'disc_backup'] as const)('is null for a %s track', (kind) => {
		expect(ripPlanSummary([createTrack({ kind })], job('mkv_all'))).toBeNull();
	});

	it('counts only the ticked titles for the per-title method', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB, 30 * GB], [true, false, true]), job('per_title'));
		expect(s).toEqual({ titles: 3, bytes: 40 * GB, unticked: 1, mode: 'per_title', started: false });
	});

	it('reads per title in auto when a title is unticked, as Start will', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB], [true, false]), job('auto'));
		expect(s).toMatchObject({ bytes: 10 * GB, mode: 'per_title' });
	});

	it('reads the whole disc in auto when every title is ticked', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB], [true, true]), job('auto'));
		expect(s).toMatchObject({ bytes: 30 * GB, mode: 'mkv_all' });
	});

	it('leaves out the titles MakeMKV cannot rip: no read writes them, and auto does not count them as unticked', () => {
		const all = tracks([10 * GB, 20 * GB, 30 * GB], [true, true, false]);
		all[2] = { ...all[2], unrippable: true };
		expect(ripPlanSummary(all, job('auto'))).toEqual({
			titles: 2,
			bytes: 30 * GB,
			unticked: 0,
			mode: 'mkv_all',
			started: false
		});
	});

	it('is null when MakeMKV can rip none of the titles', () => {
		expect(ripPlanSummary([createTrack({ unrippable: true })], job('mkv_all'))).toBeNull();
	});

	it('counts every title for the mkv all method', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB], [true, false]), job('mkv_all'));
		expect(s).toMatchObject({ bytes: 30 * GB, unticked: 1, mode: 'mkv_all' });
	});

	it('reads the whole disc for a job with no method', () => {
		expect(ripPlanSummary(tracks([GB], [false]), job(null))?.mode).toBe('mkv_all');
	});

	it('takes the invocation Start recorded, whatever the ticks say now', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB], [true, true]), ran('per_title'));
		expect(s).toMatchObject({ mode: 'per_title', started: true, bytes: 30 * GB });
	});

	it('reads the whole disc for a started job that recorded no invocation', () => {
		const s = ripPlanSummary(tracks([GB], [true]), { rip_method: 'auto', rip_invocation: null, status: 'ripping' });
		expect(s).toMatchObject({ mode: 'mkv_all', started: true });
	});

	it('prefers the actual size over the estimate', () => {
		const t = [createTrack({ size_bytes: 5 * GB, expected_size_bytes: 9 * GB })];
		expect(ripPlanSummary(t, job('mkv_all'))?.bytes).toBe(5 * GB);
	});

	it('leaves the size unknown when a counted title has none', () => {
		expect(ripPlanSummary(tracks([10 * GB, null], [true, true]), job('mkv_all'))?.bytes).toBeNull();
	});

	it('ignores the size of an unticked title in a per-title read', () => {
		expect(ripPlanSummary(tracks([10 * GB, null], [true, false]), job('per_title'))?.bytes).toBe(10 * GB);
	});
});

const summary = (o: Partial<RipPlanSummary>): RipPlanSummary => ({
	titles: 4,
	bytes: 58.3 * GB,
	unticked: 2,
	mode: 'per_title',
	started: false,
	...o
});

describe('ripPlanWarning', () => {
	it('warns for mkv all with unticked titles', () => {
		expect(ripPlanWarning(summary({ mode: 'mkv_all', bytes: 116.6 * GB }))).toBe(
			'All 4 titles still rip (about 116.6 GB). Unticked titles are only left out of the transcode.'
		);
	});

	it('drops the size when unknown', () => {
		expect(ripPlanWarning(summary({ mode: 'mkv_all', bytes: null }))).toBe(
			'All 4 titles still rip. Unticked titles are only left out of the transcode.'
		);
	});

	it('is null for per-title mode, for nothing unticked and after Start', () => {
		expect(ripPlanWarning(summary({}))).toBeNull();
		expect(ripPlanWarning(summary({ mode: 'mkv_all', unticked: 0 }))).toBeNull();
		expect(ripPlanWarning(summary({ mode: 'mkv_all', started: true }))).toBeNull();
	});
});

describe('rowRipState', () => {
	type RowJob = Parameters<typeof rowRipState>[1];
	const before = (rip_method: RowJob['rip_method']): RowJob => ({
		rip_method,
		rip_invocation: null,
		status: 'awaiting_review',
		metadata_json: {}
	});
	const after = (rip_invocation: RowJob['rip_invocation'], min: number | null = 120): RowJob => ({
		rip_method: 'auto',
		rip_invocation,
		status: 'ripping',
		metadata_json: { rip_min_length_seconds: min }
	});
	const track = (status: TrackStatus, excluded = false, seconds: number | null = 3000) => ({
		status,
		excluded,
		seconds
	});

	it('leaves a ticked title before Start alone', () => {
		expect(rowRipState(track('queued'), before('auto'), null)).toEqual({ locked: null, mark: null, noName: null });
	});

	it.each(['auto', 'per_title'] as const)('says an unticked title is skipped at Start when the method is %s', (m) => {
		const s = rowRipState(track('queued', true), before(m), null);
		expect(s.locked).toBeNull();
		expect(s.mark?.text).toBe('skipped at Start');
		expect(s.noName).toBe('Not transcoded');
	});

	it('says an unticked title of a full-disc method still rips', () => {
		const s = rowRipState(track('queued', true), before('mkv_all'), null);
		expect(s.locked).toBeNull();
		expect(s.mark?.text).toBe('rips, not transcoded');
		expect(s.noName).toBe('Not transcoded');
	});

	it('shows the rip percent of a title being ripped', () => {
		const s = rowRipState(track('in_progress'), after('per_title'), 42.4);
		expect(s).toEqual({ locked: null, mark: { text: 'ripping 42%', tone: 'ripping', title: null }, noName: null });
		expect(rowRipState(track('in_progress'), after('per_title'), null).mark?.text).toBe('ripping');
	});

	it('locks a title a per-title rip skipped', () => {
		const s = rowRipState(track('skipped', true), after('per_title'), null);
		expect(s.locked).toBe('Not ripped: it was unticked at Start. Rip the disc again to get it.');
		expect(s.mark?.text).toBe('not ripped');
		expect(s.noName).toBe('No file');
	});

	it('locks a title whose rip was cancelled', () => {
		const s = rowRipState(track('cancelled', true), after('per_title'), null);
		expect(s.locked).toBe('Not ripped: its rip was cancelled. Rip the disc again to get it.');
		expect(s.noName).toBe('No file');
	});

	it('keeps an unticked title of a full-disc rip includable', () => {
		const s = rowRipState(track('done', true), after('mkv_all'), null);
		expect(s.locked).toBeNull();
		expect(s.mark?.text).toBe('ripped, not transcoded');
		expect(s.noName).toBeNull();
	});

	it('locks a title shorter than the rip minimum, naming the minimum', () => {
		const s = rowRipState(track('failed', true, 45), after('mkv_all', 120), null);
		expect(s.locked).toBe('Not ripped: shorter than the 2:00 minimum this rip used.');
		expect(s.mark?.text).toBe('not ripped: under 2:00');
		expect(s.noName).toBe('No file');
	});

	it('locks a failed title and keeps its name editable', () => {
		const s = rowRipState(track('failed', false, 3000), after('per_title', 120), null);
		expect(s.locked).toBe('Rip failed: there is no file to transcode.');
		expect(s.mark).toEqual({ text: 'rip failed', tone: 'failed', title: null });
		expect(s.noName).toBeNull();
	});

	it('reads a failure as a rip failure when the minimum is unknown', () => {
		expect(rowRipState(track('failed', false, 45), after('mkv_all', null), null).mark?.text).toBe('rip failed');
	});
});
