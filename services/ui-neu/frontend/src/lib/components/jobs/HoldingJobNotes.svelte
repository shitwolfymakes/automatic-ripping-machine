<script lang="ts">
	// One line per other job holding a path the session writes: the job,
	// linked to its page, when it ripped, and what that means for the apply.
	import type { HoldingJobCopy } from '$lib/sessions/apply-collisions';

	interface Props {
		holders: HoldingJobCopy[];
	}

	let { holders }: Props = $props();
</script>

{#each holders as h (h.jobId)}
	<p class="holding-job-notes-line" data-testid="holding-job">
		<a href={h.href} class="holding-job-notes-link">{h.title}</a>{h.rest}
	</p>
{/each}

<style>
	.holding-job-notes-line {
		margin-top: 0.5rem;
	}
	.holding-job-notes-link {
		text-decoration: underline;
	}
</style>
