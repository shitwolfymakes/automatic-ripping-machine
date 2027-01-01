import { describe, it, expect } from 'vitest';
import { createTrack } from '$lib/__fixtures__/job';
import { buildRows } from '$lib/episodes/episode-model';
import { plan } from '$lib/__fixtures__/job';
import { rowRipState, tickMeaning, tickTitle } from '../rip-plan';
import type { RipInvocation, TrackStatus } from '$lib/types/api.gen';

type Job = Parameters<typeof tickMeaning>[1];

/** A job before Start, with the plan the backend sends: `reads` is how Start would read the disc, null while no plan
 *  is made (MakeMKV's titles are awaited). No invocation is recorded yet. */
const job = (reads: RipInvocation | null, status: Job['status'] = 'awaiting_review'): Job => ({
	rip_method: 'auto',
	rip_invocation: null,
	rip_plan: reads && plan(reads),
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
		['mkv_all', 'awaiting_review', 'queued', 'transcode-only'],
		[null, 'awaiting_review', 'queued', 'transcode-only'],
		[null, 'ripping', 'queued', 'transcode-only'],
		['per_title', 'ripped', 'queued', 'transcode-only'],
		['per_title', 'ripped', 'done', 'transcode-only'],
		['per_title', 'awaiting_review', 'skipped', 'not-ripped'],
		[null, 'ripping', 'cancelled', 'not-ripped']
	] as const)('plan %s, job %s, track %s is %s', (reads, status, trackStatus, expected) => {
		expect(tickMeaning({ status: trackStatus }, job(reads, status))).toBe(expected);
	});

	it.each(['auto', 'per_title', 'mkv_all'] as const)(
		"with no plan yet, a %s job's tick only names the transcode: its own method is not the one in force",
		(rip_method) => {
			const waiting: Job = { ...job(null), rip_method };
			expect(tickMeaning({ status: 'queued' }, waiting)).toBe('transcode-only');
			expect(tickMeaning({ status: 'queued' }, { ...waiting, status: 'ripping' })).toBe('transcode-only');
		}
	);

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

	it('only picks the transcode while auto plans to rip the whole disc', () => {
		expect(tickMeaning({ status: 'queued' }, job('mkv_all'))).toBe('transcode-only');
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
			expect(tickMeaning({ status: 'queued', kind }, job(null, 'ripping'))).toBe('transcode-only');
		}
	);

	it('a track that names its kind as a video title follows the plan', () => {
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

describe('rowRipState', () => {
	type RowJob = Parameters<typeof rowRipState>[1];
	const before = (rip_method: RowJob['rip_method'], reads: RipInvocation | null = null): RowJob => ({
		rip_method,
		rip_invocation: null,
		rip_plan: reads && plan(reads),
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

	it('reads a running rip as started for a job with no method, and as not started for one awaiting its invocation', () => {
		const running = (rip_method: RowJob['rip_method']): RowJob => ({ ...before(rip_method), status: 'ripping' });
		expect(rowRipState(track('queued', true), running(null), null)).toEqual({
			mark: { text: 'not transcoded', tone: 'note', title: null },
			noName: null
		});
		expect(rowRipState(track('queued', true), running('auto'), null).noName).toBe('Not transcoded');
	});

	it('leaves a ticked title before Start alone', () => {
		expect(rowRipState(track('queued'), before('auto'), null)).toEqual({ mark: null, noName: null });
	});

	it('says an unticked title is skipped at Start when the plan reads single titles', () => {
		const s = rowRipState(track('queued', true), before('auto', 'per_title'), null);
		expect(s.mark?.text).toBe('skipped at Start');
		expect(s.noName).toBe('Not transcoded');
	});

	it('says an unticked title still rips when the plan reads the whole disc', () => {
		const s = rowRipState(track('queued', true), before('auto', 'mkv_all'), null);
		expect(s.mark?.text).toBe('rips, not transcoded');
		expect(s.noName).toBe('Not transcoded');
	});

	it.each(['auto', 'per_title', 'mkv_all'] as const)(
		'with no plan yet, an unticked title of a %s job carries no mark: its own method is not the one in force',
		(m) => {
			expect(rowRipState(track('queued', true), before(m), null)).toEqual({ mark: null, noName: 'Not transcoded' });
		}
	);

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
	const before = (reads: RipInvocation | null, status: RowJob['status'] = 'awaiting_review'): RowJob => ({
		rip_method: 'auto',
		rip_invocation: null,
		rip_plan: reads && plan(reads),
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
		['per_title', 'skipped at Start', 'Start rips only the ticked titles'],
		['mkv_all', 'rips, not transcoded', 'The whole disc is ripped; an unticked title is left out of the transcode']
	] as const)('before Start, an unticked title of a planned %s rip reads "%s"', (reads, text, title) => {
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, before(reads), null)).toEqual({
			mark: { text, tone: 'note', title },
			noName: 'Not transcoded'
		});
	});

	it('before Start, an unticked title with no plan carries no mark', () => {
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, before(null), null)).toEqual({
			mark: null,
			noName: 'Not transcoded'
		});
	});

	it.each(['created', 'awaiting_user_id', 'identified', 'awaiting_review'] as const)(
		'a job in %s has not started',
		(status) => {
			expect(
				rowRipState({ status: 'queued', excluded: true, seconds: 600 }, before('per_title', status), null).mark?.text
			).toBe('skipped at Start');
		}
	);

	it('counts a job as started once it records its invocation, even in a pre-rip state', () => {
		const job: RowJob = { ...before('per_title'), rip_invocation: 'mkv_all' };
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
