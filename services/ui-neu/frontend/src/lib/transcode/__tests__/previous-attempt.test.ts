import { describe, it, expect } from 'vitest';
import { previousAttemptNote } from '../previous-attempt';

describe('previousAttemptNote', () => {
	it.each(['queued', 'in_progress'] as const)('reads the reason a %s task lost its previous attempt', (status) => {
		expect(previousAttemptNote({ status, last_error: 'its transcoder stayed silent and was stopped' })).toBe(
			'Previous attempt stopped: its transcoder stayed silent and was stopped'
		);
	});

	it.each(['queued', 'in_progress'] as const)('is null for a %s task with no reason', (status) => {
		expect(previousAttemptNote({ status, last_error: null })).toBeNull();
	});

	it.each(['failed', 'done'] as const)('is null for a %s task: its last_error is not a note', (status) => {
		expect(previousAttemptNote({ status, last_error: 'boom' })).toBeNull();
	});
});
