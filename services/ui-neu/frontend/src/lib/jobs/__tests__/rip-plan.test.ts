import { describe, it, expect } from 'vitest';
import { createTrack } from '$lib/__fixtures__/job';
import { buildRows } from '$lib/episodes/episode-model';
import { plan } from '$lib/__fixtures__/job';
import { rowRipState, tickMeaning, tickTitle } from '../rip-plan';
import type { TrackStatus } from '$lib/types/api.gen';

type Job = Parameters<typeof tickMeaning>[1];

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

	it('only picks the transcode while auto plans to rip the whole disc', () => {
		const auto = { ...job('auto'), rip_plan: plan('mkv_all') };
		expect(tickMeaning({ status: 'queued' }, auto)).toBe('transcode-only');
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
			locked: "Not in MakeMKV's list",
			mark: { text: "can't rip", tone: 'note', title: "Not in MakeMKV's list" },
			noName: 'No file'
		});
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

	it('says an unticked title still rips when auto will read the whole disc', () => {
		expect(rowRipState(track('queued', true), { ...before('auto'), rip_plan: plan('mkv_all') }, null).mark?.text).toBe(
			'rips, not transcoded'
		);
		expect(
			rowRipState(track('queued', true), { ...before('auto'), rip_plan: plan('per_title') }, null).mark?.text
		).toBe('skipped at Start');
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
		expect(rowRipState(failed(30), after(905), null).locked).toBe(
			'Not ripped: shorter than the 15:05 minimum this rip used.'
		);
	});

	it('locks a too-short title the same way whether it was ticked or not', () => {
		expect(rowRipState(failed(30, false), after(120), null)).toEqual(rowRipState(failed(30, true), after(120), null));
	});

	it('compares the length the row shows: the measured one before the scan estimate', () => {
		const tracks = [
			createTrack({ id: 'trk_m', status: 'failed', duration_seconds: 130, expected_duration_seconds: 100 }),
			createTrack({ id: 'trk_e', status: 'failed', duration_seconds: null, expected_duration_seconds: 100 })
		];
		const [measured, estimated] = buildRows(tracks, { sources: {}, pin: {}, tracks: [] }, null);
		expect(rowRipState(measured, after(120), null).mark?.text).toBe('rip failed');
		expect(rowRipState(estimated, after(120), null).mark?.text).toBe('not ripped: under 2:00');
	});

	it.each([
		['auto', 'skipped at Start', 'Start rips only the ticked titles'],
		['per_title', 'skipped at Start', 'Start rips only the ticked titles'],
		['mkv_all', 'rips, not transcoded', 'The whole disc is ripped; an unticked title is left out of the transcode']
	] as const)('before Start, an unticked title of a %s rip reads "%s"', (method, text, title) => {
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, before(method), null)).toEqual({
			locked: null,
			mark: { text, tone: 'note', title },
			noName: 'Not transcoded'
		});
	});

	it('before Start, an unticked title with no rip method carries no mark', () => {
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, before(null), null)).toEqual({
			locked: null,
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
			locked: null,
			mark: { text: 'not transcoded', tone: 'note', title: null },
			noName: null
		});
	});

	it('after Start, an unticked title not ripped yet reads "not transcoded" and keeps its name', () => {
		expect(rowRipState({ status: 'queued', excluded: true, seconds: 600 }, after(120), null)).toEqual({
			locked: null,
			mark: { text: 'not transcoded', tone: 'note', title: null },
			noName: null
		});
	});

	it('after Start, a ticked title ripped or waiting carries nothing', () => {
		for (const status of ['queued', 'done'] as const) {
			expect(rowRipState({ status, excluded: false, seconds: 600 }, after(120), null)).toEqual({
				locked: null,
				mark: null,
				noName: null
			});
		}
	});

	it('an unticked title being ripped by a full-disc rip shows its percent and keeps its name', () => {
		expect(rowRipState({ status: 'in_progress', excluded: true, seconds: 600 }, after(120), 7)).toEqual({
			locked: null,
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

	it('a skipped or cancelled title is locked whatever its tick', () => {
		for (const status of ['skipped', 'cancelled'] as const) {
			for (const excluded of [true, false]) {
				const s = rowRipState({ status, excluded, seconds: 600 }, after(120), null);
				expect(s.locked).not.toBeNull();
				expect(s.mark).toEqual({ text: 'not ripped', tone: 'note', title: null });
				expect(s.noName).toBe('No file');
			}
		}
	});
});
