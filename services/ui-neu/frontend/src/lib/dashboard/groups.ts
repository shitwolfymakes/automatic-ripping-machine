// Sorts the dashboard's active jobs into its sections. Pure rules; the page
// owns the state.
import type { JobView } from '$lib/types/api.gen';
import { isAwaitingAction } from '$lib/jobs/status';
import { isReviewCardStatus } from '$lib/jobs/status-groups';
import { isRippedAwaitingIdentity } from '$lib/jobs/review';

interface ActiveJobGroups {
	scanning: JobView[];
	waiting: JobView[];
	ripping: JobView[];
	finishing: JobView[];
}

// Whether a job shows as a review card in the Waiting section.
function isWaiting(j: JobView, dismissed: ReadonlySet<string>): boolean {
	if (dismissed.has(j.id)) return false;
	// In review (awaiting identification or review, or identified and waiting
	// to start), OR post-rip awaiting a transcode session (ripped/ripped_partial,
	// no session in flight) — these come BACK as a rich review card so the
	// operator can apply a session + fix metadata. A ripped job still without an
	// identity and no session lands here through isAwaitingAction; once its
	// session runs or ends it leaves, like any other ripped job.
	return isReviewCardStatus(j.status ?? '') || isAwaitingAction(j);
}

// Whether a job is in Finishing: ripped and waiting on a session, with an
// identity. One still without an identity waits on that, not on a session.
function isFinishing(j: JobView, waitingIds: ReadonlySet<string>): boolean {
	return isAwaitingAction(j) && !isRippedAwaitingIdentity(j) && !waitingIds.has(j.id);
}

export function groupActiveJobs(active: JobView[], dismissed: ReadonlySet<string>): ActiveJobGroups {
	const scanning = active.filter((j) => j.status?.toLowerCase() === 'created');
	const waiting = active.filter((j) => isWaiting(j, dismissed));
	const waitingIds = new Set(waiting.map((j) => j.id));
	const ripping = active.filter((j) => j.status?.toLowerCase() === 'ripping');
	// A job shown as a review card in Waiting does not also show in Finishing.
	const finishing = active.filter((j) => isFinishing(j, waitingIds));
	return { scanning, waiting, ripping, finishing };
}
