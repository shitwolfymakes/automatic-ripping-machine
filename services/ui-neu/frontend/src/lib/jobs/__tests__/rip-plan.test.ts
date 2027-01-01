import { describe, it, expect } from 'vitest';
import { createTrack } from '$lib/__fixtures__/job';
import { ripPlanLine, ripPlanSummary, ripPlanWarning, tickMeaning, tickTitle, type RipPlanSummary } from '../rip-plan';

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
		['per_title', 'ripping', 'queued', 'rip-and-transcode'],
		['auto', 'ripping', 'queued', 'rip-and-transcode'],
		['mkv_all', 'ripping', 'queued', 'transcode-only'],
		[null, 'ripping', 'queued', 'transcode-only'],
		['per_title', 'ripped', 'queued', 'transcode-only'],
		['auto', 'ripped', 'done', 'transcode-only'],
		['per_title', 'awaiting_review', 'skipped', 'not-ripped'],
		['per_title', 'ripping', 'cancelled', 'not-ripped']
	] as const)('method %s, job %s, track %s is %s', (method, status, trackStatus, expected) => {
		expect(tickMeaning({ status: trackStatus }, job(method, status))).toBe(expected);
	});

	it.each([
		['per_title', 'queued', 'rip-unless-unticked'],
		['per_title', 'in_progress', 'transcode-only'],
		['per_title', 'done', 'transcode-only'],
		['mkv_all', 'queued', 'transcode-only'],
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

	it('an untick no longer skips a queued title once the per-title rip has ended', () => {
		expect(tickMeaning({ status: 'queued' }, ran('per_title', 'ripped'))).toBe('transcode-only');
	});

	it('a whole-disc track of a per-title rip under way is not skipped by an untick', () => {
		expect(tickMeaning({ status: 'queued', kind: 'disc_backup' }, ran('per_title'))).toBe('transcode-only');
	});

	it.each(['audio_track', 'data_dump', 'disc_backup'] as const)(
		'a %s track is read whole, so its tick only picks the transcode',
		(kind) => {
			expect(tickMeaning({ status: 'queued', kind }, job('per_title'))).toBe('transcode-only');
			expect(tickMeaning({ status: 'queued', kind }, job('auto', 'ripping'))).toBe('transcode-only');
		}
	);

	it('a track that names its kind as a video title follows the method', () => {
		expect(tickMeaning({ status: 'queued', kind: 'video_title' }, job('per_title'))).toBe('rip-and-transcode');
	});
});

describe('tickTitle', () => {
	it('words each meaning', () => {
		expect(tickTitle('rip-and-transcode')).toBe('Rip and transcode this title');
		expect(tickTitle('rip-unless-unticked')).toBe(
			'Rip and transcode this title. Unticked now, it is not ripped and cannot be ticked again'
		);
		expect(tickTitle('transcode-only')).toBe('Include this title in the transcode');
		expect(tickTitle('not-ripped')).toBe('Not ripped: unticked before a per-title rip reached it, or cancelled');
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
		expect(s).toEqual({ titles: 3, ticked: 2, bytes: 40 * GB, unticked: 1, mode: 'per_title', started: false });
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
			ticked: 2,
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
		expect(s).toMatchObject({ ticked: 1, bytes: 30 * GB, unticked: 1, mode: 'mkv_all' });
	});

	it('reads the whole disc for a job with no method', () => {
		expect(ripPlanSummary(tracks([GB], [false]), job(null))?.mode).toBe('mkv_all');
	});

	it('takes the invocation Start recorded, whatever the ticks say now', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB], [true, true]), ran('per_title'));
		expect(s).toMatchObject({ mode: 'per_title', started: true, bytes: 30 * GB });
	});

	it('reads the whole disc for a finished rip that recorded no invocation', () => {
		const s = ripPlanSummary(tracks([GB], [true]), job('auto', 'ripped'));
		expect(s).toMatchObject({ mode: 'mkv_all', started: true });
	});

	it('is not frozen while a rip started before MakeMKV listed its titles has no invocation', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB], [true, false]), job('auto', 'ripping'));
		expect(s).toMatchObject({ mode: 'per_title', started: false, bytes: 10 * GB });
	});

	it('is frozen for a running rip of a job with no method', () => {
		expect(ripPlanSummary(tracks([GB], [true]), job(null, 'ripping'))).toMatchObject({ started: true });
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
	ticked: 2,
	bytes: 58.3 * GB,
	unticked: 2,
	mode: 'per_title',
	started: false,
	...o
});

describe('ripPlanLine', () => {
	it('states the per-title rip', () => {
		expect(ripPlanLine(summary({}))).toBe('Rips 2 of 4 titles, about 58.3 GB');
	});

	it('states the mkv all rip with the transcode count', () => {
		expect(ripPlanLine(summary({ mode: 'mkv_all', bytes: 116.6 * GB }))).toBe(
			'Rips all 4 titles, about 116.6 GB. 2 transcode.'
		);
	});

	it('drops the size clause when a size is unknown', () => {
		expect(ripPlanLine(summary({ bytes: null }))).toBe('Rips 2 of 4 titles');
		expect(ripPlanLine(summary({ mode: 'mkv_all', bytes: null }))).toBe('Rips all 4 titles. 2 transcode.');
	});

	it('speaks only of the transcode after Start', () => {
		expect(ripPlanLine(summary({ started: true }))).toBe('2 of 4 titles transcode');
		expect(ripPlanLine(summary({ started: true, mode: 'mkv_all' }))).toBe('2 of 4 titles transcode');
	});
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
		expect(ripPlanWarning(summary({ mode: 'mkv_all', unticked: 0, ticked: 4 }))).toBeNull();
		expect(ripPlanWarning(summary({ mode: 'mkv_all', started: true }))).toBeNull();
	});
});
