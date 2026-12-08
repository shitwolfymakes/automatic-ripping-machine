// What a review card says about a held or missed identify.
import type { IdentifyAttempt, IdentitySuggestion, JobView } from '$lib/types/api.gen';
import { isAwaitingIdentity, isRipped } from '$lib/jobs/status-groups';
import { providerLabel } from '$lib/settings/provider-labels';
import { closestMiss, identifyMatchOf } from '$lib/jobs/match-explain';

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

/**
 * True for a CD MusicBrainz missed: flagged `unidentified` with no held
 * suggestion. A CD MusicBrainz found but held for confirmation carries the
 * same flag plus an `identity_suggestion`, so it is not a miss.
 */
export function isCdMusicBrainzMiss(
	job: { disc_type?: JobView['disc_type']; metadata_json?: JobView['metadata_json'] } | null | undefined
): boolean {
	return (
		job?.disc_type === 'cd' && job.metadata_json?.flags?.unidentified === true && identitySuggestionOf(job) === null
	);
}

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
	const attempts: IdentifyAttempt[] = meta?.identify_attempts ?? [];
	if (attempts.length === 0) return null;
	const outcomes = attempts.map((a) => a.outcome);
	if (outcomes.includes('no_sources')) return 'No online source is switched on for this kind of disc.';
	if (outcomes.every((o) => o === 'not_configured')) return 'No API keys are saved for the sources in your lists.';
	if (outcomes.includes('timeout') && !outcomes.includes('miss')) return 'The lookup timed out. Try the search below.';
	// The searched title: the weighted search's own first query, else the last title search that names one.
	// The whole-dispatch timeout entry (no source) carries a message, not a title.
	const match = identifyMatchOf(job);
	const searched =
		match?.queries?.[0]?.text ?? attempts.findLast((a) => a.step === 'title' && a.source != null && a.detail)?.detail;
	const title = searched || job.title?.trim() || 'this disc';
	// The CD card's search is MusicSearch: there is no source to switch.
	if (job.disc_type === 'cd') return `No source found a close match for "${title}".`;
	const closest = closestMiss(match);
	const named = closest ? ` Closest: ${closest}.` : '';
	return `No close match for "${title}".${named} Try another source in the search below.`;
}

/**
 * True when the rip finished before the disc got an identity: the ripped
 * placeholder, or a ripped (or partial) job still flagged `unidentified`.
 * Resolving such a job sends its files on to their session (the after-rip
 * pass), so the card asks for the identity rather than a session.
 */
export function isRippedAwaitingIdentity(
	job: Pick<JobView, 'status'> & { metadata_json?: JobView['metadata_json'] }
): boolean {
	return isRipped(job.status) && (isAwaitingIdentity(job.status) || isIdentifyMiss(job));
}

const MAX_FAILED_ATTEMPT_LINES = 5;

/**
 * Why each source that failed (timed out or errored) on a missed identify
 * did so, one `<Provider>: <reason>` line per distinct failure, at most five.
 * A source's reason falls back to the attempt's detail, then its outcome. A
 * job that is not a miss, or has no failed attempt, gives an empty list.
 */
export function failedAttemptLines(
	job: Pick<JobView, 'status'> & { metadata_json?: JobView['metadata_json'] }
): string[] {
	if (!isIdentifyMiss(job)) return [];
	const lines = new Set<string>();
	for (const a of job.metadata_json?.identify_attempts ?? []) {
		if (a.source && (a.outcome === 'timeout' || a.outcome === 'error'))
			lines.add(`${providerLabel(a.source)}: ${a.reason || a.detail || a.outcome}`);
	}
	return [...lines].slice(0, MAX_FAILED_ATTEMPT_LINES);
}

const CONFIRM_TITLE_STATUSES = new Set(['awaiting_review', 'awaiting_user_id']);

// Badge fill and the ink that reads on it (WCAG AA 4.5:1). White fails on the
// amber, cyan and violet accents, so those take the dark ink.
const ACCENT_AMBER = { accent: 'var(--color-accent-1)', ink: 'var(--color-on-frame-accent)' };
const ACCENT_CYAN = { accent: 'var(--color-accent-4)', ink: 'var(--color-on-frame-accent)' };
const ACCENT_VIOLET = { accent: 'var(--color-accent-3)', ink: 'var(--color-on-frame-accent)' };
const PRIMARY = { accent: 'var(--color-primary)', ink: 'var(--color-on-primary)' };

const badge = (label: string, c: { accent: string; ink: string }) => ({ label, ...c });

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
export function reviewPhaseBadge(job: BadgeJob): { label: string; accent: string; ink: string } {
	const s = job.status?.toLowerCase() ?? '';
	if (s === 'awaiting_review' && previouslyRippedJobId(job)) return badge('ALREADY RIPPED', ACCENT_CYAN);
	const rippedNeedsIdentity = isRippedAwaitingIdentity(job);
	if ((CONFIRM_TITLE_STATUSES.has(s) || rippedNeedsIdentity) && identitySuggestionOf(job))
		return badge('CONFIRM TITLE', ACCENT_CYAN);
	if (s === 'awaiting_review') return badge('REVIEW', ACCENT_AMBER);
	if (s === 'awaiting_user_id' || rippedNeedsIdentity) return badge('IDENTIFY', ACCENT_CYAN);
	if (s === 'identified') return badge('READY', PRIMARY);
	if (s === 'ripped' || s === 'ripped_partial') {
		const held = (job.parked_applications ?? []).length > 0;
		return badge(held ? 'RIPPED | SESSION HELD' : 'RIPPED | NEEDS SESSION', ACCENT_VIOLET);
	}
	return badge(s.toUpperCase(), PRIMARY);
}
