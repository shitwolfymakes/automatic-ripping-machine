import { describe, it, expect } from 'vitest';
import type { JobStatus } from '$lib/types/api.gen';
import {
	isLive,
	isTranscoding,
	isWorking,
	isInProgress,
	isAwaitingIdentity,
	isPostRipStatus,
	isReviewCardStatus,
	isRipped
} from '../status-groups';

const ALL: JobStatus[] = [
	'created',
	'awaiting_user_id',
	'identified',
	'awaiting_review',
	'ripping',
	'ripped',
	'ripped_partial',
	'ripped_awaiting_identify',
	'abandoned',
	'failed'
];

describe('isInProgress', () => {
	const IN_PROGRESS = ['created', 'awaiting_user_id', 'identified', 'awaiting_review', 'ripping'];
	it.each(ALL)('raw status %s with no transcode', (s) => {
		expect(isInProgress({ status: s, transcode_progress: null })).toBe(IN_PROGRESS.includes(s));
	});
	it('a ripped job that is transcoding is in progress', () => {
		expect(
			isInProgress({
				status: 'ripped',
				transcode_progress: { state: 'transcoding', tasks_total: 1, tasks_done: 0, tasks_failed: 0, percent: 10 }
			})
		).toBe(true);
	});
	it('a ripped job whose transcode is done is not in progress', () => {
		expect(
			isInProgress({
				status: 'ripped',
				transcode_progress: { state: 'done', tasks_total: 1, tasks_done: 1, tasks_failed: 0, percent: 100 }
			})
		).toBe(false);
	});
});

describe('isLive', () => {
	it.each(ALL)('raw status %s with no transcode', (s) => {
		expect(isLive({ status: s, transcode_progress: null })).toBe(s !== 'abandoned' && s !== 'failed');
	});
	it('is no longer live once every transcode task was stopped', () => {
		expect(
			isLive({
				status: 'ripped',
				transcode_progress: { state: 'cancelled', tasks_total: 1, tasks_done: 0, tasks_failed: 0, percent: 0 }
			})
		).toBe(false);
	});
	it('stays live while a ripped job transcodes', () => {
		expect(
			isLive({
				status: 'ripped',
				transcode_progress: { state: 'transcoding', tasks_total: 1, tasks_done: 0, tasks_failed: 0, percent: 10 }
			})
		).toBe(true);
	});
	it.each(['done', 'done_partial', 'failed'] as const)('stops once the transcode is %s', (state) => {
		expect(
			isLive({
				status: 'ripped',
				transcode_progress: { state, tasks_total: 1, tasks_done: 1, tasks_failed: 0, percent: 100 }
			})
		).toBe(false);
	});
	it('treats an unknown future status as live', () => {
		expect(isLive({ status: 'some_new_status' as JobStatus, transcode_progress: null })).toBe(true);
	});
});

describe('isAwaitingIdentity', () => {
	it.each(ALL)('%s', (s) => {
		expect(isAwaitingIdentity(s)).toBe(s === 'awaiting_user_id' || s === 'ripped_awaiting_identify');
	});
});

describe('isRipped', () => {
	const RIPPED = ['ripped', 'ripped_partial', 'ripped_awaiting_identify'];
	it.each(RIPPED)('%s is ripped', (s) => {
		expect(isRipped(s)).toBe(true);
	});
	it.each(ALL.filter((s) => !RIPPED.includes(s)))('%s is not ripped', (s) => {
		expect(isRipped(s)).toBe(false);
	});
	it.each(['RIPPED', '', 'unknown', 'constructor'])('is false for %j', (s) => {
		expect(isRipped(s)).toBe(false);
	});
});

describe('isPostRipStatus', () => {
	it.each(ALL)('%s', (s) => {
		expect(isPostRipStatus(s)).toBe(['ripped', 'ripped_partial', 'ripped_awaiting_identify'].includes(s));
	});
});

describe('isReviewCardStatus', () => {
	const REVIEW = ['awaiting_user_id', 'ripped_awaiting_identify', 'awaiting_review', 'identified'];
	it.each(REVIEW)('%s is on the review card', (s) => {
		expect(isReviewCardStatus(s)).toBe(true);
	});
	it('lower-cases its argument', () => {
		expect(isReviewCardStatus('AWAITING_REVIEW')).toBe(true);
	});
	it.each(ALL.filter((s) => !REVIEW.includes(s)))('%s is not on the review card', (s) => {
		expect(isReviewCardStatus(s)).toBe(false);
	});
	it('is false for an unknown or empty status', () => {
		expect(isReviewCardStatus('video_ripping')).toBe(false);
		expect(isReviewCardStatus('')).toBe(false);
	});
});

describe('isTranscoding', () => {
	it('is true only while a ripped job has a transcode in flight', () => {
		expect(
			isTranscoding({
				status: 'ripped',
				transcode_progress: { state: 'transcoding', tasks_total: 1, tasks_done: 0, tasks_failed: 0, percent: 10 }
			})
		).toBe(true);
		expect(
			isTranscoding({
				status: 'ripped_partial',
				transcode_progress: { state: 'transcoding', tasks_total: 1, tasks_done: 0, tasks_failed: 0, percent: 10 }
			})
		).toBe(true);
		expect(isTranscoding({ status: 'ripped', transcode_progress: null })).toBe(false);
		expect(isTranscoding({ status: 'ripping', transcode_progress: null })).toBe(false);
		const done = { state: 'done' as const, tasks_total: 1, tasks_done: 1, tasks_failed: 0, percent: 100 };
		expect(isTranscoding({ status: 'ripped', transcode_progress: done })).toBe(false);
	});
});

describe('isWorking', () => {
	it('is true while the disc rips or a transcode runs, and at no other time', () => {
		const transcoding = { state: 'transcoding' as const, tasks_total: 1, tasks_done: 0, tasks_failed: 0, percent: 10 };
		expect(isWorking({ status: 'ripping', transcode_progress: null })).toBe(true);
		expect(isWorking({ status: 'ripped', transcode_progress: transcoding })).toBe(true);
		for (const s of ALL.filter((s) => s !== 'ripping')) {
			expect(isWorking({ status: s, transcode_progress: null })).toBe(false);
		}
	});
});
