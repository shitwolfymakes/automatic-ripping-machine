import type { IconName } from '$lib/ui/icons/icon-names';

/**
 * Map a status to a themeable CSS variable reference suitable for inline
 * `style="background: ${statusAccentVar(status)}"` use. Falls back to the
 * primary brand color so unrecognized statuses still pick up theme tinting.
 *
 * Accepts three vocabularies (see the generated `$lib/types/api.gen`):
 *   - v3 JobStatus values (created ... failed), plus the effective statuses
 *     transcoding / complete / transcode_failed from effectiveJobStatus()
 *   - transcode task and track statuses (queued, in_progress, done, cancelled)
 *   - application statuses (waiting_identify, running, done_partial)
 */
export function statusAccentVar(status: string | null | undefined): string {
	switch (status?.toLowerCase()) {
		case 'created':
		case 'preparing': // ISO rip scanning / unpacking its image, no job yet
			return 'var(--color-status-scanning)';
		case 'identified': // queued to rip
		case 'ripping':
			return 'var(--color-status-ripping)';
		case 'transcoding':
			return 'var(--color-status-transcoding)';
		case 'complete':
		case 'done':
		case 'ripped':
			return 'var(--color-status-success)';
		case 'failed':
		case 'transcode_failed':
		case 'done_partial':
			return 'var(--color-status-error)';
		case 'awaiting_user_id':
		case 'awaiting_review': // held for the timed review gate
		case 'ripped_partial':
		case 'ripped_awaiting_identify':
		case 'waiting_identify':
			return 'var(--color-status-waiting)';
		default: // incl. abandoned, queued, in_progress, running, cancelled: neutral
			return 'var(--color-primary)';
	}
}

/**
 * Map a status string to a CSS class. Accepts three vocabularies (see the
 * generated `$lib/types/api.gen`):
 *   - v3 JobStatus values (created ... failed), plus the effective statuses
 *     transcoding / complete / transcode_failed from effectiveJobStatus()
 *   - transcode task and track statuses (queued, in_progress, done, cancelled)
 *   - application statuses (waiting_identify, running, done_partial)
 */
export function statusColor(status: string | null | undefined): string {
	switch (status?.toLowerCase()) {
		case 'created': // disc inserted, not yet identified
		case 'preparing': // ISO rip scanning / unpacking its image, no job yet
			return 'status-scanning';
		case 'awaiting_user_id': // needs manual identification
		case 'awaiting_review': // held for the timed review gate
		case 'ripped_awaiting_identify': // ripped, still needs ID
		case 'waiting_identify':
		case 'ripped_partial': // rip finished with some titles failed
			return 'status-warning';
		case 'identified': // identified, queued/ready to rip
		case 'ripping':
			return 'status-active';
		case 'transcoding':
			return 'status-processing';
		case 'complete': // effectiveJobStatus() rollup for a fully-transcoded job
		case 'done': // transcode task terminal success
		case 'ripped': // rip complete (terminal)
			return 'status-success';
		case 'failed':
		case 'transcode_failed': // ripped OK but some/all tracks failed to transcode
		case 'done_partial': // transcode finished with some titles failed
			return 'status-error';
		default: // incl. abandoned, queued, in_progress, running, cancelled
			return 'status-unknown';
	}
}

// The icon a status surface draws beside its wording (the job page's hero
// badge, the track row's Ripping chip): the job editor design's States board,
// with the five statuses it did not draw placed by the same families. The
// small task and track statuses (queued, in_progress, running, cancelled,
// skipped) are text only by design and have no entry.
const STATUS_ICONS: Partial<Record<string, IconName>> = {
	created: 'loader',
	preparing: 'loader',
	awaiting_review: 'clock',
	identified: 'clock',
	awaiting_user_id: 'clock',
	ripped_awaiting_identify: 'clock',
	waiting_identify: 'clock',
	ripping: 'rip',
	ripped: 'check-circle',
	complete: 'check-circle',
	done: 'check-circle',
	ripped_partial: 'warning',
	done_partial: 'warning',
	transcoding: 'transcode',
	transcode_failed: 'x-circle',
	failed: 'x-circle',
	transcode_cancelled: 'ban',
	abandoned: 'ban'
};

/** The icon drawn beside a status, or undefined for a status the design leaves as text. */
export function statusIcon(status: string | null | undefined): IconName | undefined {
	return STATUS_ICONS[status?.toLowerCase() ?? ''];
}

const STATUS_LABELS: Record<string, string> = {
	// v3 JobStatus values (packages/arm_common enums.py)
	created: 'Created',
	awaiting_user_id: 'Awaiting ID',
	awaiting_review: 'Ready: review',
	identified: 'Identified',
	ripping: 'Ripping',
	ripped: 'Ripped',
	ripped_partial: 'Ripped (partial)',
	ripped_awaiting_identify: 'Ripped (awaiting ID)',
	abandoned: 'Abandoned',
	failed: 'Failed',
	// effective statuses (effectiveJobStatus)
	transcoding: 'Transcoding',
	complete: 'Complete',
	transcode_failed: 'Transcode failed',
	transcode_cancelled: 'Transcode cancelled',
	// task / track / application statuses
	queued: 'Queued',
	in_progress: 'In Progress',
	done: 'Done',
	cancelled: 'Cancelled',
	skipped: 'Not ripped',
	waiting_identify: 'Waiting to identify',
	running: 'Running',
	done_partial: 'Done (partial)'
};

export function statusLabel(status: string | null | undefined): string {
	if (!status) return 'Unknown';
	const key = status.toLowerCase();
	// Unmapped statuses (future additions) humanize instead of leaking raw:
	// "some_new_state" → "Some New State", never lowercase verbatim.
	return (
		STATUS_LABELS[key] ??
		key
			.split('_')
			.map((w) => (w ? w[0].toUpperCase() + w.slice(1) : w))
			.join(' ')
	);
}

// The job page's status badge reads in full (the job editor design's States board); every other
// surface keeps the short statusLabel.
const STATUS_HEADLINES: Record<string, string> = {
	created: 'Identifying',
	preparing: 'Identifying',
	awaiting_user_id: 'Waiting for an ID',
	awaiting_review: 'Waiting for review',
	identified: 'Queued to rip',
	ripped: 'Ripped, waiting for a session',
	ripped_partial: 'Ripped with failures',
	ripped_awaiting_identify: 'Ripped, waiting for an ID'
};

/** The job page badge's wording for a job status; statuses it does not name read as statusLabel. */
export function statusHeadline(status: string | null | undefined): string {
	return STATUS_HEADLINES[status?.toLowerCase() ?? ''] ?? statusLabel(status);
}
