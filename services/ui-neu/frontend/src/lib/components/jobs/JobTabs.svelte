<script lang="ts">
	import type { JobView } from '$lib/types/api.gen';
	import { visibleTabs, type JobPanels, type JobTab } from '$lib/stores/job-panels.svelte';

	interface Props {
		job: JobView;
		panels: JobPanels;
	}

	let { job, panels }: Props = $props();

	const LABELS: Record<JobTab, string> = { disc: 'Disc', search: 'Search', metadata: 'Metadata', log: 'Log' };

	let tabs = $derived(visibleTabs(job));
	let active = $derived(panels.shown(job));

	// A tab that stops being offered (Search once the rip starts) drops back to Disc,
	// so it does not reopen when it comes back.
	$effect(() => {
		if (active !== panels.tab) panels.show(active);
	});
</script>

<div class="flex job-detail-panel-toggle-bar" role="tablist" aria-label="Job sections">
	{#each tabs as tab (tab)}
		<button
			type="button"
			role="tab"
			class="job-detail-panel-tab"
			aria-selected={active === tab}
			onclick={() => panels.show(tab)}>{LABELS[tab]}</button
		>
	{/each}
</div>

<style>
	.job-detail-panel-toggle-bar {
		border-top: 1px solid var(--color-border);
		background: color-mix(in srgb, var(--color-surface) 50%, transparent);
	}
	.job-detail-panel-tab {
		flex: 1 1 0%;
		padding: 0.625rem 1rem;
		text-align: center;
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 500;
		color: var(--color-text-muted);
		transition: color var(--motion-fast) var(--ease);
	}
	.job-detail-panel-tab:hover {
		color: var(--color-text-secondary);
	}
	.job-detail-panel-tab[aria-selected='true'] {
		color: var(--color-primary);
		border-bottom: 2px solid var(--color-primary);
		background: var(--color-primary-tint-1);
	}
</style>
