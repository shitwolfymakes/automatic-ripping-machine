import { describe, it, expect } from 'vitest';
import { createTrack } from '$lib/__fixtures__/job';
import { buildRows } from '$lib/episodes/episode-model';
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
		expect(s).toEqual({
			titles: 3,
			bytes: 40 * GB,
			unticked: 1,
			mode: 'per_title',
			started: false,
			tickedShare: null
		});
	});

	it('reads per title in auto when a title is unticked, as Start will', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB], [true, false]), job('auto'));
		expect(s).toMatchObject({ bytes: 10 * GB, mode: 'per_title' });
	});

	it('reads the whole disc in auto when every title is ticked', () => {
		const s = ripPlanSummary(tracks([10 * GB, 20 * GB], [true, true]), job('auto'));
		expect(s).toMatchObject({ bytes: 30 * GB, mode: 'mkv_all' });
	});

	// The backend's test_rip_snapshot.py runs the same disc: five episodes and a 9-minute extra, in MB.
	const KOLCHAK = [9739, 9550, 9736, 8867, 8394, 969];
	const ONLY_EXTRA = [false, false, false, false, false, true];
	const ONE_EPISODE = [true, false, false, false, false, false];
	const ALL_EPISODES = [true, true, true, true, true, false];
	it.each([
		['only the extra', ONLY_EXTRA, 50, 'per_title'],
		['one episode', ONE_EPISODE, 50, 'per_title'],
		['every episode', ALL_EPISODES, 50, 'mkv_all'],
		['every episode', ALL_EPISODES, 100, 'per_title'],
		['every episode', ALL_EPISODES, null, 'per_title'],
		['every title', KOLCHAK.map(() => true), 50, 'mkv_all'],
		['every title', KOLCHAK.map(() => true), 100, 'mkv_all'],
		['only the extra', ONLY_EXTRA, 0, 'mkv_all']
	] as const)('auto with %s ticked (%j) and a threshold of %s rips %s', (_, ticked, percent, mode) => {
		const s = ripPlanSummary(tracks(KOLCHAK, [...ticked]), { ...job('auto'), rip_auto_full_disc_percent: percent });
		expect(s?.mode).toBe(mode);
	});

	it('rips the whole disc when the ticked share is exactly the threshold', () => {
		const at = (rip_auto_full_disc_percent: number) =>
			ripPlanSummary(tracks([75, 25], [true, false]), { ...job('auto'), rip_auto_full_disc_percent });
		expect(at(75)?.mode).toBe('mkv_all');
		expect(at(76)?.mode).toBe('per_title');
	});

	it('weighs by running time when a size is missing, and by title count when neither is known', () => {
		const timed = tracks([90, null], [true, false]).map((t, i) => ({ ...t, duration_seconds: i ? 90 : 10 }));
		expect(ripPlanSummary(timed, { ...job('auto'), rip_auto_full_disc_percent: 50 })?.mode).toBe('per_title');
		const blank = tracks([null, null, null, null], [true, true, true, false]).map((t) => ({
			...t,
			duration_seconds: null,
			expected_duration_seconds: null
		}));
		expect(ripPlanSummary(blank, { ...job('auto'), rip_auto_full_disc_percent: 75 })?.mode).toBe('mkv_all');
		expect(ripPlanSummary(blank, { ...job('auto'), rip_auto_full_disc_percent: 76 })?.mode).toBe('per_title');
	});

	it('weighs by running time when every size is zero, and by title count when every time is too', () => {
		const half = { ...job('auto'), rip_auto_full_disc_percent: 50 };
		const timed = tracks([0, 0], [true, false]).map((t, i) => ({ ...t, duration_seconds: i ? 90 : 10 }));
		expect(ripPlanSummary(timed, half)?.mode).toBe('per_title');
		const still = timed.map((t) => ({ ...t, duration_seconds: 0 }));
		expect(ripPlanSummary(still, half)?.mode).toBe('mkv_all');
	});

	it('records the ticked share only when auto rips the whole disc with a title unticked', () => {
		const auto = { ...job('auto'), rip_auto_full_disc_percent: 50 };
		expect(ripPlanSummary(tracks(KOLCHAK, ALL_EPISODES), auto)?.tickedShare).toBeCloseTo(97.95, 2);
		expect(ripPlanSummary(tracks(KOLCHAK, ONE_EPISODE), auto)?.tickedShare).toBeNull();
		expect(ripPlanSummary(tracks([1], [true]), auto)?.tickedShare).toBeNull();
		expect(ripPlanSummary(tracks([9, 1], [true, false]), job('mkv_all'))?.tickedShare).toBeNull();
	});

	it('leaves out the titles MakeMKV cannot rip: no read writes them, and auto does not count them as unticked', () => {
		const all = tracks([10 * GB, 20 * GB, 30 * GB], [true, true, false]);
		all[2] = { ...all[2], unrippable: true };
		expect(ripPlanSummary(all, job('auto'))).toEqual({
			titles: 2,
			bytes: 30 * GB,
			unticked: 0,
			mode: 'mkv_all',
			started: false,
			tickedShare: null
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
	bytes: 58.3 * GB,
	unticked: 2,
	mode: 'per_title',
	started: false,
	tickedShare: null,
	...o
});

describe('ripPlanWarning', () => {
	it('warns for mkv all with unticked titles', () => {
		expect(ripPlanWarning(summary({ mode: 'mkv_all', bytes: 116.6 * GB }))).toBe(
			'All 4 titles still rip (about 116.6 GB). Unticked titles are only left out of the transcode.'
		);
	});

	it.each([
		[97.95, '97%'],
		[50, '50%'],
		[0.4, 'less than 1%']
	])('gives the reason when auto rips the whole disc with %s%% ticked', (tickedShare, share) => {
		expect(ripPlanWarning(summary({ mode: 'mkv_all', bytes: 47 * GB, tickedShare }))).toBe(
			`Auto rips the whole disc (about 47 GB): the ticked titles are ${share} of it. The unticked titles are only left out of the transcode.`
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

	it.each([true, false])('locks a title MakeMKV does not list, with the reason (excluded: %s)', (excluded) => {
		expect(rowRipState({ ...track('queued', excluded), unrippable: true }, before('auto'), null)).toEqual({
			mark: { text: "can't rip", tone: 'note', title: "Not in MakeMKV's list" },
			noName: 'No file'
		});
	});

	it('leaves a ticked title before Start alone', () => {
		expect(rowRipState(track('queued'), before('auto'), null)).toEqual({ mark: null, noName: null });
	});

	it.each(['auto', 'per_title'] as const)('says an unticked title is skipped at Start when the method is %s', (m) => {
		const s = rowRipState(track('queued', true), before(m), null);
		expect(s.mark?.text).toBe('skipped at Start');
		expect(s.noName).toBe('Not transcoded');
	});

	it('says an unticked title of a full-disc method still rips', () => {
		const s = rowRipState(track('queued', true), before('mkv_all'), null);
		expect(s.mark?.text).toBe('rips, not transcoded');
		expect(s.noName).toBe('Not transcoded');
	});

	it('says an unticked title still rips when auto will read the whole disc', () => {
		expect(rowRipState(track('queued', true), before('auto'), null, 'mkv_all').mark?.text).toBe('rips, not transcoded');
		expect(rowRipState(track('queued', true), before('auto'), null, 'per_title').mark?.text).toBe('skipped at Start');
	});

	it('shows the rip percent of a title being ripped', () => {
		const s = rowRipState(track('in_progress'), after('per_title'), 42.4);
		expect(s).toEqual({ mark: { text: 'ripping 42%', tone: 'ripping', title: null }, noName: null });
		expect(rowRipState(track('in_progress'), after('per_title'), null).mark?.text).toBe('ripping');
	});

	it('says a title a per-title rip skipped, or whose rip was cancelled, has no file', () => {
		for (const status of ['skipped', 'cancelled'] as const) {
			const s = rowRipState(track(status, true), after('per_title'), null);
			expect(s.mark?.text).toBe('not ripped');
			expect(s.noName).toBe('No file');
		}
	});

	it("reads can't rip for a title MakeMKV did not list whatever its status, skipped at rip-start included", () => {
		const s = rowRipState({ ...track('skipped', true), unrippable: true }, after('mkv_all'), null);
		expect(s.mark).toEqual({ text: "can't rip", tone: 'note', title: "Not in MakeMKV's list" });
		expect(s.noName).toBe('No file');
	});

	it('leaves the Include box to tickMeaning: only a skipped or cancelled title is not ripped', () => {
		const job = after('per_title');
		expect(tickMeaning(track('skipped'), job)).toBe('not-ripped');
		expect(tickMeaning(track('cancelled'), job)).toBe('not-ripped');
		expect(tickMeaning(track('failed'), job)).toBe('transcode-only');
		expect(tickMeaning(track('failed', true, 45), job)).toBe('transcode-only');
	});

	it('keeps an unticked title of a full-disc rip includable', () => {
		const s = rowRipState(track('done', true), after('mkv_all'), null);
		expect(s.mark?.text).toBe('ripped, not transcoded');
		expect(s.noName).toBeNull();
	});

	it('says a title shorter than the rip minimum has no file, naming the minimum', () => {
		const s = rowRipState(track('failed', true, 45), after('mkv_all', 120), null);
		expect(s.mark?.text).toBe('not ripped: under 2:00');
		expect(s.noName).toBe('No file');
	});

	it('marks a failed title and keeps its name editable', () => {
		const s = rowRipState(track('failed', false, 3000), after('per_title', 120), null);
		expect(s.mark).toEqual({ text: 'rip failed', tone: 'failed', title: null });
		expect(s.noName).toBeNull();
	});

	it('reads a failure as a rip failure when the minimum is unknown', () => {
		expect(rowRipState(track('failed', false, 45), after('mkv_all', null), null).mark?.text).toBe('rip failed');
	});
});

describe('rowRipState boundaries', () => {
	type RowJob = Parameters<typeof rowRipState>[1];
	const before = (rip_method: RowJob['rip_method'], status: RowJob['status'] = 'awaiting_review'): RowJob => ({
		rip_method,
		rip_invocation: null,
		status,
		metadata_json: {}
	});
	const after = (min: number | null | undefined, rip_invocation: RowJob['rip_invocation'] = 'mkv_all'): RowJob => ({
		rip_method: 'auto',
		rip_invocation,
		status: 'ripped',
		metadata_json: min === undefined ? {} : { rip_min_length_seconds: min }
	});
	const failed = (seconds: number | null, excluded = false) => ({ status: 'failed' as const, excluded, seconds });

	it('reads a title exactly at the minimum as a failed rip, not as too short', () => {
		expect(rowRipState(failed(120), after(120), null).mark?.text).toBe('rip failed');
		expect(rowRipState(failed(119), after(120), null).mark?.text).toBe('not ripped: under 2:00');
	});

	it('reads a failure as a rip failure when the length is unknown', () => {
		const s = rowRipState(failed(null), after(120), null);
		expect(s.mark?.text).toBe('rip failed');
		expect(s.noName).toBeNull();
	});

	it.each([
		['missing', undefined],
		['null', null]
	] as const)('reads a failure as a rip failure when the recorded minimum is %s', (_, min) => {
		expect(rowRipState(failed(10), after(min), null).mark?.text).toBe('rip failed');
	});

	it('formats the minimum as m:ss, for a per-title rip too', () => {
		expect(rowRipState(failed(30, true), after(90, 'per_title'), null).mark?.text).toBe('not ripped: under 1:30');
		expect(rowRipState(failed(30), after(905), null).mark?.text).toBe('not ripped: under 15:05');
	});

	it('reads a too-short title the same way whether it was ticked or not', () => {
		expect(rowRipState(failed(30, false), after(120), null)).toEqual(rowRipState(failed(30, true), after(120), null));
	});

	it("compares the length the row shows, in the ripper's order: the scan estimate before a measured length", () => {
		const tracks = [
			createTrack({ id: 'trk_e', status: 'failed', duration_seconds: 130, expected_duration_seconds: 100 }),
			createTrack({ id: 'trk_m', status: 'failed', duration_seconds: 130, expected_duration_seconds: null })
		];
		const [estimated, measured] = buildRows(tracks, { sources: {}, pin: {}, tracks: [] }, null);
		expect(estimated.length).toBe('1:40');
		expect(rowRipState(estimated, after(120), null).mark?.text).toBe('not ripped: under 2:00');
		expect(measured.length).toBe('2:10');
		expect(rowRipState(measured, after(120), null).mark?.text).toBe('rip failed');
	});

	it.each([
		['auto', 'skipped at Start', 'Start rips only the ticked titles'],
		['per_title', 'skipped at Start', 'Start rips only the ticked titles'],
		['mkv_all', 'rips, not transcoded', 'The whole disc is ripped; an unticked title is left out of the transcode']
	] as const)('before Start, an unticked title of a %s rip reads "%s"', (method, text, title) => {
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, before(method), null)).toEqual({
			mark: { text, tone: 'note', title },
			noName: 'Not transcoded'
		});
	});

	it('before Start, an unticked title with no rip method carries no mark', () => {
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, before(null), null)).toEqual({
			mark: null,
			noName: 'Not transcoded'
		});
	});

	it.each(['created', 'awaiting_user_id', 'identified', 'awaiting_review'] as const)(
		'a job in %s has not started',
		(status) => {
			expect(
				rowRipState({ status: 'queued', excluded: true, seconds: 600 }, before('auto', status), null).mark?.text
			).toBe('skipped at Start');
		}
	);

	it('counts a job as started once it records its invocation, even in a pre-rip state', () => {
		const job: RowJob = { ...before('auto'), rip_invocation: 'mkv_all' };
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, job, null)).toEqual({
			mark: { text: 'not transcoded', tone: 'note', title: null },
			noName: null
		});
	});

	it('after Start, an unticked title not ripped yet reads "not transcoded" and keeps its name', () => {
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, after(120), null)).toEqual({
			mark: { text: 'not transcoded', tone: 'note', title: null },
			noName: null
		});
	});

	it('after Start, a ticked title ripped or waiting carries nothing', () => {
		for (const status of ['queued', 'done'] as const) {
			expect(rowRipState({ status, excluded: false, seconds: 600 }, after(120), null)).toEqual({
				mark: null,
				noName: null
			});
		}
	});

	it('an unticked title being ripped by a full-disc rip shows its percent and keeps its name', () => {
		expect(rowRipState({ status: 'in_progress', excluded: true, seconds: 600 }, after(120), 7)).toEqual({
			mark: { text: 'ripping 7%', tone: 'ripping', title: null },
			noName: null
		});
	});

	it('rounds the rip percent', () => {
		const ripping = { status: 'in_progress' as const, excluded: false, seconds: 600 };
		expect(rowRipState(ripping, after(120), 42.5).mark?.text).toBe('ripping 43%');
		expect(rowRipState(ripping, after(120), 0).mark?.text).toBe('ripping 0%');
		expect(rowRipState(ripping, after(120), 100).mark?.text).toBe('ripping 100%');
	});

	it('a skipped or cancelled title has no file whatever its tick', () => {
		for (const status of ['skipped', 'cancelled'] as const) {
			for (const excluded of [true, false]) {
				const s = rowRipState({ status, excluded, seconds: 600 }, after(120), null);
				expect(s.mark).toEqual({ text: 'not ripped', tone: 'note', title: null });
				expect(s.noName).toBe('No file');
			}
		}
	});
});
