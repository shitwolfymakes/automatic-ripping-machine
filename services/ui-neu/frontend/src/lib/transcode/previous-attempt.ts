import type { TranscodeTaskView } from '$lib/types/api.gen';

/**
 * Why a queued or running task's previous attempt was taken from its
 * transcoder, as the transcode cards show it. The backend's stale-claim
 * sweep leaves that reason in `last_error` when it requeues the task; on a
 * failed task `last_error` is the failure instead. Null when there is none.
 */
export function previousAttemptNote(task: Pick<TranscodeTaskView, 'status' | 'last_error'>): string | null {
	if (task.status !== 'queued' && task.status !== 'in_progress') return null;
	return task.last_error ? `Previous attempt stopped: ${task.last_error}` : null;
}
