import type { TranscodeTaskView } from '$lib/types/api.gen';

type TaskState = Pick<TranscodeTaskView, 'status' | 'pool'>;

/**
 * Whether a task can be stopped: it is running, in progress or queued with its transcoder spawned (its pool set).
 * The backend's stop route takes the same tasks (`transcode_task_blocks_job_delete` with `spawned`).
 */
export function canStopTask(task: TaskState): boolean {
	return task.status === 'in_progress' || (task.status === 'queued' && task.pool != null);
}

/** Whether a task can be retried: it failed or was stopped. The backend's retry route takes the same tasks. */
export function canRetryTask(task: Pick<TranscodeTaskView, 'status'>): boolean {
	return task.status === 'failed' || task.status === 'cancelled';
}
