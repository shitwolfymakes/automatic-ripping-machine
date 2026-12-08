// What a review card says about a held or missed identify.
import type { IdentitySuggestion, JobView } from '$lib/types/api.gen';

type BadgeJob = Pick<JobView, 'status' | 'title' | 'transcode_progress'> & {
	metadata_json?: JobView['metadata_json'];
	parked_applications?: JobView['parked_applications'];
};

/**
 * The earlier rip a held disc matched (on_previously_ripped = hold), or null.
 * A job held for this reason has no countdown: it waits for Rip again or
 * Discard.
 */
export function previouslyRippedJobId(
	job: { metadata_json?: JobView['metadata_json'] } | null | undefined
): string | null {
	const id = job?.metadata_json?.previously_ripped?.job_id;
	return typeof id === 'string' && id ? id : null;
}

/**
 * The confident match identify held for confirmation (the media type's
 * auto-apply switch is off), or null. Accepting it applies the title.
 */
export function identitySuggestionOf(
	job: { metadata_json?: JobView['metadata_json'] } | null | undefined
): IdentitySuggestion | null {
	return job?.metadata_json?.identity_suggestion ?? null;
}

type MissAttempt = { source?: unknown; step?: unknown; outcome?: unknown; detail?: unknown };

/**
 * True when identify's automatic match missed and no one has resolved the
 * title since: awaiting_user_id, or `flags.unidentified` (resolve clears it).
 * A title on such a job came from the disc, not from a match or the operator.
 */
export function isIdentifyMiss(job: Pick<JobView, 'status'> & { metadata_json?: JobView['metadata_json'] }): boolean {
	return job.status === 'awaiting_user_id' || job.metadata_json?.flags?.unidentified === true;
}

/**
 * One line saying why identify's automatic match missed, from the attempts
 * it stored (`metadata_json.identify_attempts`), or null: the job is not a
 * miss (see isIdentifyMiss), or it has no attempts (jobs identified before
 * the list existed).
 */
export function missReason(
	job: Pick<JobView, 'status' | 'title'> & {
		disc_type?: JobView['disc_type'];
		metadata_json?: JobView['metadata_json'];
	}
): string | null {
	const meta = job.metadata_json;
	if (!isIdentifyMiss(job)) return null;
	const attempts = (meta?.identify_attempts ?? []) as MissAttempt[];
	if (attempts.length === 0) return null;
	const outcomes = attempts.map((a) => a.outcome);
	if (outcomes.includes('no_sources')) return 'No online source is switched on for this kind of disc.';
	if (outcomes.every((o) => o === 'not_configured')) return 'No API keys are saved for the sources in your lists.';
	if (outcomes.includes('timeout') && !outcomes.includes('miss')) return 'The lookup timed out. Try the search below.';
	// The searched title: the last title search that names one. The
	// whole-dispatch timeout entry (no source) carries a message, not a title.
	const searched = attempts.findLast(
		(a) => a.step === 'title' && a.source != null && typeof a.detail === 'string' && a.detail
	)?.detail as string | undefined;
	const title = searched || job.title?.trim() || 'this disc';
	// The CD card's search is MusicSearch: there is no source to switch.
	if (job.disc_type === 'cd') return `No source found a close match for "${title}".`;
	return `No source found a close match for "${title}". Try another source in the search below.`;
}

const CONFIRM_TITLE_STATUSES = new Set(['awaiting_review', 'awaiting_user_id', 'ripped_awaiting_identify']);

/**
 * The header phase pill for any job rendered as a review card. Pre-rip statuses
 * map to REVIEW / IDENTIFY / READY; a post-rip job reads RIPPED | SESSION HELD
 * when a session is parked on it (the rip-complete fan-out could not queue it),
 * else RIPPED | NEEDS SESSION (the review card switches either to NEEDS TITLE
 * when the title is missing; a missing session is the hard transcode blocker,
 * so it wins when both are missing). Accent uses the same `var(--token, #hex)` fallback idiom as
 * the dashboard section frames; `--color-violet-500` is undefined so its #hex is
 * authoritative.
 */
export function reviewPhaseBadge(job: BadgeJob): { label: string; accent: string } {
	const s = job.status?.toLowerCase() ?? '';
	if (s === 'awaiting_review' && previouslyRippedJobId(job))
		return { label: 'ALREADY RIPPED', accent: 'var(--color-accent-4)' };
	if (CONFIRM_TITLE_STATUSES.has(s) && identitySuggestionOf(job))
		return { label: 'CONFIRM TITLE', accent: 'var(--color-accent-4)' };
	if (s === 'awaiting_review') return { label: 'REVIEW', accent: 'var(--color-accent-1)' };
	if (s === 'awaiting_user_id' || s === 'ripped_awaiting_identify')
		return { label: 'IDENTIFY', accent: 'var(--color-accent-4)' };
	if (s === 'identified') return { label: 'READY', accent: 'var(--color-primary)' };
	if (s === 'ripped' || s === 'ripped_partial') {
		const held = (job.parked_applications ?? []).length > 0;
		return { label: held ? 'RIPPED | SESSION HELD' : 'RIPPED | NEEDS SESSION', accent: 'var(--color-accent-3)' };
	}
	return { label: s.toUpperCase(), accent: 'var(--color-primary)' };
}
