import { describe, it, expect } from 'vitest';
import { transcodeTaskNote } from '../task-note';

describe('transcodeTaskNote', () => {
	it.each(['queued', 'in_progress'] as const)('reads the reason a %s task lost its previous attempt', (status) => {
		expect(transcodeTaskNote({ status, last_error: 'its transcoder stayed silent and was stopped' })).toBe(
			'Previous attempt stopped: its transcoder stayed silent and was stopped'
		);
	});

	it('reads who stopped a cancelled task', () => {
		expect(transcodeTaskNote({ status: 'cancelled', last_error: 'Stopped by admin' })).toBe('Stopped by admin');
	});

	it.each(['queued', 'in_progress', 'cancelled'] as const)('is null for a %s task with no reason', (status) => {
		expect(transcodeTaskNote({ status, last_error: null })).toBeNull();
	});

	it.each(['failed', 'done'] as const)('is null for a %s task: its last_error is not a note', (status) => {
		expect(transcodeTaskNote({ status, last_error: 'boom' })).toBeNull();
	});
});
