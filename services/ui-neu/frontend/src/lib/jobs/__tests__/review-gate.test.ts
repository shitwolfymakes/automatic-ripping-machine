import { describe, it, expect } from 'vitest';
import type { JobView, TitlesReadView } from '$lib/types/api.gen';
import { reviewGateOf } from '$lib/jobs/review-gate';

const job = (status: string, extra: Record<string, unknown> = {}) =>
	({ status, title: 'X', metadata_json: {}, ...extra }) as unknown as JobView;
const titles = (state: string) => ({ state }) as unknown as TitlesReadView;

describe('reviewGateOf', () => {
	it('awaiting_review is the review gate and can start', () => {
		const g = reviewGateOf(job('awaiting_review'), undefined, false);
		expect(g.isReviewGate).toBe(true);
		expect(g.canStart).toBe(true);
		expect(g.ripStarted).toBe(false);
	});

	it.each(['identified', 'awaiting_user_id'])('%s can start and has not ripped', (status) => {
		const g = reviewGateOf(job(status), undefined, false);
		expect(g.canStart).toBe(true);
		expect(g.isReviewGate).toBe(false);
		expect(g.ripStarted).toBe(false);
	});

	it('a job before review has not started ripping and cannot start', () => {
		const g = reviewGateOf(job('created'), undefined, false);
		expect(g.ripStarted).toBe(false);
		expect(g.canStart).toBe(false);
	});

	it.each(['ripping', 'failed', 'abandoned'])('%s has started ripping and cannot start', (status) => {
		const g = reviewGateOf(job(status), undefined, false);
		expect(g.ripStarted).toBe(true);
		expect(g.canStart).toBe(false);
	});

	it('a ripped identified job is post-rip', () => {
		const g = reviewGateOf(job('ripped'), undefined, false);
		expect(g.isPostRip).toBe(true);
		expect(g.ripStarted).toBe(true);
		expect(g.canStart).toBe(false);
	});

	it('a ripped job with a transcode in its rollup is no longer post-rip', () => {
		const running = reviewGateOf(
			job('ripped', {
				transcode_progress: { state: 'transcoding', tasks_total: 1, tasks_done: 0, tasks_failed: 0, percent: 10 }
			}),
			undefined,
			false
		);
		expect(running.isPostRip).toBe(false);
		expect(running.ripStarted).toBe(true);
		const done = { state: 'done' as const, tasks_total: 1, tasks_done: 1, tasks_failed: 0, percent: 100 };
		expect(reviewGateOf(job('ripped_partial', { transcode_progress: done }), undefined, false).isPostRip).toBe(false);
	});

	it('a ripped job awaiting identity can start but is not post-rip', () => {
		const g = reviewGateOf(job('ripped_awaiting_identify'), undefined, false);
		expect(g.rippedNeedsIdentity).toBe(true);
		expect(g.canStart).toBe(true);
		expect(g.isPostRip).toBe(false);
		expect(g.ripStarted).toBe(true);
	});

	it('a failed title read offers the whole disc only at the review gate', () => {
		const gate = reviewGateOf(job('awaiting_review'), titles('failed'), false);
		expect(gate.titlesFailed).toBe(true);
		expect(gate.wholeDiscOffered).toBe(true);
		const identified = reviewGateOf(job('identified'), titles('failed'), false);
		expect(identified.titlesFailed).toBe(true);
		expect(identified.wholeDiscOffered).toBe(false);
	});

	it('a pending title read blocks start with a reason', () => {
		expect(reviewGateOf(job('awaiting_review'), titles('pending'), false).startBlocked).not.toBeNull();
		expect(reviewGateOf(job('awaiting_review'), titles('ready'), false).startBlocked).toBeNull();
	});

	it('retryPending needs a pending read', () => {
		expect(reviewGateOf(job('awaiting_review'), titles('pending'), true).retryPending).toBe(true);
		expect(reviewGateOf(job('awaiting_review'), titles('ready'), true).retryPending).toBe(false);
		expect(reviewGateOf(job('awaiting_review'), titles('pending'), false).retryPending).toBe(false);
	});

	it('reviewStatus overrides only the review gate', () => {
		const g = reviewGateOf(job('identified'), titles('failed'), false, 'awaiting_review');
		expect(g.isReviewGate).toBe(true);
		expect(g.wholeDiscOffered).toBe(true);
		expect(g.canStart).toBe(true);
		const post = reviewGateOf(job('ripped'), undefined, false, 'awaiting_review');
		expect(post.isReviewGate).toBe(true);
		expect(post.canStart).toBe(false);
		expect(post.isPostRip).toBe(true);
	});

	it('a ripped_partial identified job is post-rip', () => {
		const g = reviewGateOf(job('ripped_partial'), undefined, false);
		expect(g.isPostRip).toBe(true);
		expect(g.ripStarted).toBe(true);
	});

	it('a ripped_partial job is post-rip once identified, and needs identity while flagged unidentified', () => {
		const ok = reviewGateOf(job('ripped_partial'), undefined, false);
		expect(ok.isPostRip).toBe(true);
		expect(ok.rippedNeedsIdentity).toBe(false);
		expect(ok.ripStarted).toBe(true);
		expect(ok.canStart).toBe(false);
		const flagged = reviewGateOf(
			job('ripped_partial', { metadata_json: { flags: { unidentified: true } } }),
			undefined,
			false
		);
		expect(flagged.rippedNeedsIdentity).toBe(true);
		expect(flagged.isPostRip).toBe(false);
		expect(flagged.ripStarted).toBe(true);
		expect(flagged.canStart).toBe(true);
	});

	it('a ripped job flagged unidentified awaits identity without the awaiting status', () => {
		const g = reviewGateOf(job('ripped', { metadata_json: { flags: { unidentified: true } } }), undefined, false);
		expect(g.rippedNeedsIdentity).toBe(true);
		expect(g.canStart).toBe(true);
		expect(g.isPostRip).toBe(false);
	});

	it('an awaiting_user_id job is not a ripped job needing identity', () => {
		const g = reviewGateOf(job('awaiting_user_id'), undefined, false);
		expect(g.rippedNeedsIdentity).toBe(false);
		expect(g.canStart).toBe(true);
		expect(g.ripStarted).toBe(false);
	});

	it('rippedNeedsIdentity follows the job status, not the live review status', () => {
		const live = reviewGateOf(job('ripped_awaiting_identify'), undefined, false, 'awaiting_review');
		expect(live.isReviewGate).toBe(true);
		expect(live.rippedNeedsIdentity).toBe(true);
		expect(live.canStart).toBe(true);
		expect(live.isPostRip).toBe(false);
		const other = reviewGateOf(job('identified'), undefined, false, 'ripped_awaiting_identify');
		expect(other.isReviewGate).toBe(false);
		expect(other.rippedNeedsIdentity).toBe(false);
	});
});
