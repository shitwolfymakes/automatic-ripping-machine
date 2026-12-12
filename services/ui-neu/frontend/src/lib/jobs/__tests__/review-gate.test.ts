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
});
