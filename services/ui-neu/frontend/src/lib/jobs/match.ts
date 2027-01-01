import type { JobMetadata } from '$lib/jobs/metadata';
import type { JobView } from '$lib/types/api.gen';
import { isIdentifyMiss } from '$lib/jobs/review';

/** The job has no match yet: no IMDb id, and no series (TV) or no title that a missed identify left (others). */
export function isUnmatched(job: JobView, jobMeta: JobMetadata, isTv: boolean): boolean {
	if (jobMeta.imdb_id) return false;
	return isTv ? !job.has_series : !job.title?.trim() || isIdentifyMiss(job);
}
