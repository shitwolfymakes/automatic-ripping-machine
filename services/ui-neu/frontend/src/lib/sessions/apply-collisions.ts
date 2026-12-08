// Reading the output-path collisions out of a session apply the server
// refused with a 409.
import { ApiError } from '$lib/api/client';
import type { CollisionInfo } from '$lib/types/api.gen';

/** The 409 body's `detail.collisions`, or null for any other error. */
export function collisionsFromApplyError(e: unknown): CollisionInfo[] | null {
	if (e instanceof ApiError && e.status === 409 && e.body && typeof e.body === 'object') {
		const detail = (e.body as { detail?: { collisions?: CollisionInfo[] } }).detail;
		if (detail?.collisions) {
			return detail.collisions;
		}
	}
	return null;
}

/** How a collision's path is taken: by a live task, a file on disk, or another track of the same apply. */
export function collisionLabel(reason: CollisionInfo['reason']): string {
	if (reason === 'existing_task') return 'queued/done in DB';
	if (reason === 'on_disk') return 'exists on disk';
	return 'duplicate within this apply';
}

/** " in job <last 8 of its id>" for a path another job holds, else ''. */
export function collisionOwnerSuffix(c: CollisionInfo, jobId: string): string {
	if (!c.existing_job_id || c.existing_job_id === jobId) return '';
	return ` in job ${c.existing_job_id.slice(-8)}`;
}

/**
 * True when another job holds one of the paths. The backend refuses
 * overwrite then (eviction only removes the applying job's own tasks), so
 * Overwrite is not offered.
 */
export function hasCrossJobCollision(collisions: CollisionInfo[], jobId: string): boolean {
	return collisions.some((c) => c.existing_job_id != null && c.existing_job_id !== jobId);
}

/** True when two tracks of the apply resolve to one path: Overwrite cannot help. */
export function hasDuplicateInRequest(collisions: CollisionInfo[]): boolean {
	return collisions.some((c) => c.reason === 'duplicate_in_request');
}
