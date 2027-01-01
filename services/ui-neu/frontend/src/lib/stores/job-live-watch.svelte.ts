// Follow a job's live progress from a component. The deriveds notify only on a
// changed value, so a fresh job object with the same id and status (every
// dashboard poll replaces the jobs array) does not re-run the effect: an
// unwatch-then-watch would close the topic for a moment and drop its stored
// sample, and the row's figure with it.
import type { JobView } from '$lib/types/api.gen';
import { jobLive } from './job-live.svelte';

/** Call during component init: watches `job()` while it has an id and a status, re-watching only when either changes. */
export function watchJobLive(job: () => Pick<JobView, 'id' | 'status'> | undefined): void {
	const id = $derived(job()?.id);
	const status = $derived(job()?.status);
	$effect(() => {
		const jobId = id;
		const jobStatus = status;
		if (jobId === undefined || jobStatus === undefined) return;
		return jobLive.watch({ id: jobId, status: jobStatus });
	});
}
