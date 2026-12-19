<script lang="ts">
	import { idLabel, idLink } from '$lib/settings/provider-labels';
	import { CROSS_REFERENCE_ID } from '$lib/jobs/metadata';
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

<div class="job-title-head">
	<StatusBadge status={effectiveJobStatus(job)} size="hero" />
</div>
<div class="job-title-row">
	<h1 class="job-detail-title">
		<InlineField
			label="Title"
			value={job.title || 'Untitled'}
			canEdit={$isAdmin && jobDetail.canResolve}
			onsave={(raw) => onsavetitle(raw)}
		/>
		{#if unmatched}<span class="job-title-unmatched">not matched yet</span>{/if}
	</h1>
	{#if job.year}
		<span class="job-detail-year">({job.year})</span>
	{/if}
	{#if jobDetail.isVideoDisc && !$isAdmin}
		<span class="badge" data-testid="media-type-text">{job.media_type === 'tv' ? 'TV' : 'Movie'}</span>
	{/if}
	{#if jobDetail.jobMeta.imdb_id && !jobDetail.isCdDisc}
		<a
			href={idLink(CROSS_REFERENCE_ID, jobDetail.jobMeta.imdb_id)}
			target="_blank"
			rel="noopener noreferrer"
			class="badge badge-imdb job-detail-imdb-badge">{idLabel(CROSS_REFERENCE_ID)}</a
		>
	{/if}

	<!-- Action buttons pushed right -->
	{@render children()}
</div>

<style>
	.job-title-head {
		display: flex;
		justify-content: center;
		padding: 1rem 1.25rem 0;
	}
	.job-title-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.75rem;
		padding: 0.875rem 1.25rem;
		border-bottom: 1px solid var(--color-border);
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
	.job-detail-year {
		font-size: 1rem;
		line-height: 1.5rem;
		color: var(--color-text-faint);
	}
	.job-detail-imdb-badge {
		border-radius: 9999px;
		padding: 0.125rem 0.625rem;
		font-size: 10px;
	}
</style>
