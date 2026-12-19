<script lang="ts">
	import type { Snippet } from 'svelte';
	import InlineField from '$lib/components/shared/InlineField.svelte';
	import StatusBadge from '$lib/components/shared/StatusBadge.svelte';
	import { isAdmin } from '$lib/stores/auth';
	import type { JobDetail } from '$lib/stores/job-detail.svelte';
	import type { JobView } from '$lib/types/api.gen';
	import { effectiveJobStatus } from '$lib/jobs/status';
	import { isUnmatched } from '$lib/jobs/match';
	import { videoKindOf } from '$lib/jobs/type';

	interface Props {
		job: JobView;
		jobDetail: JobDetail;
		onsavetitle: (raw: string) => Promise<void>;
		children: Snippet;
	}

	let { job, jobDetail, onsavetitle, children }: Props = $props();

	let unmatched = $derived(isUnmatched(job, jobDetail.jobMeta, videoKindOf(job.disc_type, job.media_type).isTv));
</script>

<div class="job-title-row">
	<div class="job-title-badge"><StatusBadge status={effectiveJobStatus(job)} size="hero" /></div>
	<h1 class="job-detail-title">
		<InlineField
			label="Title"
			value={job.title || 'Untitled'}
			canEdit={$isAdmin && jobDetail.canResolve}
			onsave={(raw) => onsavetitle(raw)}
		/>
		{#if unmatched}<span class="job-title-unmatched">not matched yet</span>{/if}
	</h1>

	<!-- Action buttons pushed right -->
	{@render children()}
</div>

<style>
	.job-title-row {
		position: relative;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.75rem;
		min-height: 4rem;
		padding: 0.875rem 1.25rem;
		border-bottom: 1px solid var(--color-border);
	}
	/* Phones and tablets: the badge takes its own line above the title. */
	.job-title-badge {
		display: flex;
		flex-basis: 100%;
		justify-content: center;
	}
	/* Wide screens: the badge sits centred over the row, as the job editor design draws it. */
	@media (min-width: 1024px) {
		.job-title-badge {
			position: absolute;
			top: 0.6875rem;
			left: 50%;
			transform: translateX(-50%);
		}
	}
	.job-detail-title {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.5rem;
		min-width: 0;
		font-size: 1.25rem;
		line-height: 1.75rem;
		font-weight: 600;
		color: var(--color-text);
	}
	.job-title-unmatched {
		font-weight: 400;
		color: var(--color-text-faint);
	}
</style>
