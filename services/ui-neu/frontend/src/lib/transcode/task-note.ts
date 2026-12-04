import type { TranscodeTaskView } from '$lib/types/api.gen';

/**
 * The note the transcode cards show under a task, from its `last_error`:
 * on a queued or running task, why its previous attempt was taken from its
 * transcoder (the backend's stale-claim sweep leaves that reason when it
 * requeues the task); on a cancelled task, who stopped it. On a failed task
 * `last_error` is the failure, shown as an error instead. Null when there is
 * no note.
 */
export function transcodeTaskNote(task: Pick<TranscodeTaskView, 'status' | 'last_error'>): string | null {
	if (!task.last_error) return null;
	switch (task.status) {
		case 'queued':
		case 'in_progress':
			return `Previous attempt stopped: ${task.last_error}`;
		case 'cancelled':
			return task.last_error;
		default:
			return null;
	}
}
