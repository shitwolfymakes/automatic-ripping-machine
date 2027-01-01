import type { JobStatus, JobView, TitlesReadView } from '$lib/types/api.gen';
import { isRippedAwaitingIdentity } from '$lib/jobs/review';
import { startBlockedReason } from '$lib/jobs/review-card';
import { effectiveJobStatus } from '$lib/jobs/status';

/** Statuses where the disc can still be started: the whole review phase. */
const START_STATUSES: readonly JobStatus[] = ['awaiting_user_id', 'awaiting_review', 'identified'];

/** Statuses before any title has been ripped. */
const PRE_RIP_STATUSES: readonly JobStatus[] = ['created', ...START_STATUSES];

export interface ReviewGate {
	/** The timed review gate (Start / countdown); other waiting statuses are identify-only. */
	isReviewGate: boolean;
	/** The rip finished before the disc got an identity. */
	rippedNeedsIdentity: boolean;
	/** "Start rip" (save + start) is available: the whole review phase, or a ripped disc still needing its identity. */
	canStart: boolean;
	/** Ripped, identified and waiting for a transcode session: no session is in the job's transcode rollup yet. */
	isPostRip: boolean;
	/** False only while no title has been ripped. */
	ripStarted: boolean;
	/** Why Start must wait for MakeMKV's title read, or null. */
	startBlocked: string | null;
	titlesFailed: boolean;
	/** A failed title read offers a whole-disc copy, at the review gate only. */
	wholeDiscOffered: boolean;
	retryPending: boolean;
}

export function reviewGateOf(
	job: JobView,
	titlesRead: TitlesReadView | undefined,
	titlesRetryPending: boolean,
	reviewStatus: JobStatus = job.status
): ReviewGate {
	const status = job.status;
	// The effective status folds the transcode rollup in: a ripped job reads `transcoding` or `complete` once a session applies.
	const effective = effectiveJobStatus(job);
	const rippedNeedsIdentity = isRippedAwaitingIdentity(job);
	// The review gate follows `reviewStatus` (the live status); everything else reads `job`.
	const isReviewGate = reviewStatus === 'awaiting_review';
	const titlesFailed = titlesRead?.state === 'failed';
	return {
		isReviewGate,
		rippedNeedsIdentity,
		canStart: START_STATUSES.includes(status) || rippedNeedsIdentity,
		isPostRip: (effective === 'ripped' || effective === 'ripped_partial') && !rippedNeedsIdentity,
		ripStarted: !PRE_RIP_STATUSES.includes(status),
		startBlocked: startBlockedReason(titlesRead?.state),
		titlesFailed,
		wholeDiscOffered: titlesFailed && isReviewGate,
		retryPending: titlesRetryPending && titlesRead?.state === 'pending'
	};
}
