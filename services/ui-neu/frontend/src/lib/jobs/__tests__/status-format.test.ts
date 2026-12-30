import { describe, it, expect } from 'vitest';
import { statusColor, statusHeadline, statusIcon, statusLabel, statusAccentVar } from '../status-format';

describe('statusColor', () => {
	it.each<[string | null, string]>([
		// v3 JobStatus
		['created', 'status-scanning'],
		['awaiting_user_id', 'status-warning'],
		['awaiting_review', 'status-warning'],
		['identified', 'status-active'],
		['ripping', 'status-active'],
		['ripped', 'status-success'],
		['ripped_partial', 'status-warning'],
		['ripped_awaiting_identify', 'status-warning'],
		['abandoned', 'status-unknown'],
		['failed', 'status-error'],
		// effective statuses
		['transcoding', 'status-processing'],
		['complete', 'status-success'],
		['transcode_failed', 'status-error'],
		// task / track / application statuses
		['done', 'status-success'],
		['queued', 'status-unknown'],
		['in_progress', 'status-unknown'],
		['running', 'status-unknown'],
		['cancelled', 'status-unknown'],
		['waiting_identify', 'status-warning'],
		['done_partial', 'status-error'],
		// Fallthrough
		['unknown', 'status-unknown'],
		[null, 'status-unknown'],
		// Names from the old status vocabulary fall through to status-unknown
		['video_ripping', 'status-unknown'],
		['success', 'status-unknown'],
		['error', 'status-unknown']
	])('statusColor(%s) = %s', (input, expected) => {
		expect(statusColor(input)).toBe(expected);
	});
});

describe('statusLabel', () => {
	it.each<[string | null, string]>([
		['created', 'Created'],
		['awaiting_review', 'Ready: review'],
		['ripping', 'Ripping'],
		['failed', 'Failed'],
		['transcoding', 'Transcoding'],
		['complete', 'Complete'],
		['transcode_failed', 'Transcode failed'],
		// TrackStatus / TranscodeTaskStatus
		['queued', 'Queued'],
		['in_progress', 'In Progress'],
		['done', 'Done'],
		['skipped', 'Not ripped'],
		['running', 'Running'],
		['waiting_identify', 'Waiting to identify'],
		['done_partial', 'Done (partial)'],
		// Unmapped statuses humanize
		['video_ripping', 'Video Ripping'],
		// A doubled underscore leaves an empty word, kept as is
		['some__state', 'Some  State'],
		[null, 'Unknown']
	])('statusLabel(%s) = %s', (input, expected) => {
		expect(statusLabel(input)).toBe(expected);
	});
});

describe('statusAccentVar', () => {
	it.each<[string | null | undefined, string]>([
		['created', 'var(--color-status-scanning)'],
		['ripping', 'var(--color-status-ripping)'],
		['identified', 'var(--color-status-ripping)'],
		['transcoding', 'var(--color-status-transcoding)'],
		['awaiting_user_id', 'var(--color-status-waiting)'],
		['awaiting_review', 'var(--color-status-waiting)'],
		['waiting_identify', 'var(--color-status-waiting)'],
		['complete', 'var(--color-status-success)'],
		['ripped', 'var(--color-status-success)'],
		['done', 'var(--color-status-success)'],
		['failed', 'var(--color-status-error)'],
		['transcode_failed', 'var(--color-status-error)'],
		['done_partial', 'var(--color-status-error)'],
		['in_progress', 'var(--color-primary)'],
		['running', 'var(--color-primary)'],
		[null, 'var(--color-primary)'],
		[undefined, 'var(--color-primary)'],
		['something-new', 'var(--color-primary)']
	])('statusAccentVar(%s) = %s', (input, expected) => {
		expect(statusAccentVar(input)).toBe(expected);
	});
});

describe('statusHeadline', () => {
	it.each([
		['created', 'Identifying'],
		['preparing', 'Identifying'],
		['awaiting_user_id', 'Waiting for an ID'],
		['awaiting_review', 'Waiting for review'],
		['identified', 'Queued to rip'],
		['ripping', 'Ripping'],
		['ripped', 'Ripped, waiting for a session'],
		['ripped_partial', 'Ripped with failures'],
		['ripped_awaiting_identify', 'Ripped, waiting for an ID'],
		['transcoding', 'Transcoding'],
		['complete', 'Complete'],
		['transcode_failed', 'Transcode failed'],
		['transcode_cancelled', 'Transcode cancelled'],
		['failed', 'Failed'],
		['abandoned', 'Abandoned'],
		['AWAITING_REVIEW', 'Waiting for review']
	])('reads %s as "%s"', (status, text) => {
		expect(statusHeadline(status)).toBe(text);
	});

	it('falls back to the short label for any other status', () => {
		expect(statusHeadline('new_thing')).toBe(statusLabel('new_thing'));
		expect(statusHeadline(null)).toBe('Unknown');
	});
});

describe('statusIcon', () => {
	// The job editor design's States board, plus the five statuses it did not draw, by the same families.
	const DRAWN: [string, string][] = [
		['created', 'loader'],
		['preparing', 'loader'],
		['awaiting_review', 'clock'],
		['identified', 'clock'],
		['awaiting_user_id', 'clock'],
		['ripped_awaiting_identify', 'clock'],
		['waiting_identify', 'clock'],
		['ripping', 'rip'],
		['ripped', 'check-circle'],
		['complete', 'check-circle'],
		['done', 'check-circle'],
		['ripped_partial', 'warning'],
		['done_partial', 'warning'],
		['transcoding', 'transcode'],
		['transcode_failed', 'x-circle'],
		['failed', 'x-circle'],
		['transcode_cancelled', 'ban'],
		['abandoned', 'ban']
	];
	// Small badges the design leaves as text; the track row's Ripping chip is the one small one with an icon.
	const PLAIN = ['queued', 'in_progress', 'running', 'cancelled', 'skipped'];

	it.each(DRAWN)('draws %s as %s', (status, icon) => {
		expect(statusIcon(status)).toBe(icon);
	});

	it('is case-insensitive', () => {
		expect(statusIcon('RIPPING')).toBe('rip');
	});

	it.each([...PLAIN, null, undefined, ''])('has no icon for %s', (status) => {
		expect(statusIcon(status)).toBeUndefined();
	});

	it('covers every status statusColor colours, or lists it as plain', () => {
		for (const [status] of DRAWN) {
			expect(statusColor(status), status).toMatch(/^status-/);
			expect(statusIcon(status), status).toBeDefined();
		}
		for (const status of PLAIN) expect(statusColor(status), status).toBe('status-unknown');
	});
});
