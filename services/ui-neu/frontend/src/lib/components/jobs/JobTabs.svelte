<script lang="ts">
	import type { JobView } from '$lib/types/api.gen';
	import { JOB_TABPANEL_ID, jobTabId, visibleTabs, type JobPanels, type JobTab } from '$lib/stores/job-panels.svelte';

	interface Props {
		job: JobView;
		panels: JobPanels;
	}

	let { job, panels }: Props = $props();

	const LABELS: Record<JobTab, string> = {
		disc: 'Disc',
		title: 'Title',
		episodes: 'Episodes',
		metadata: 'Metadata',
		log: 'Log'
	};

	let tabs = $derived(visibleTabs(job));
	let active = $derived(panels.shown(job));

	// A tab that stops being offered (Title and Episodes once the rip starts) drops back to Disc,
	// so it does not reopen when it comes back.
	$effect(() => {
		if (active !== panels.tab) panels.show(active);
	});

	// Left / Right move to the previous / next tab (wrapping) and focus it.
	function onkeydown(event: KeyboardEvent) {
		const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
		if (!step) return;
		event.preventDefault();
		const next = tabs[(tabs.indexOf(active) + step + tabs.length) % tabs.length];
		panels.show(next);
		document.getElementById(jobTabId(next))?.focus();
	}
</script>

<div class="flex job-detail-panel-toggle-bar" role="tablist" aria-label="Job sections">
	{#each tabs as tab (tab)}
		<button
			type="button"
			role="tab"
			id={jobTabId(tab)}
			class="job-detail-panel-tab"
			aria-selected={active === tab}
			aria-controls={JOB_TABPANEL_ID}
			tabindex={active === tab ? 0 : -1}
			onclick={() => panels.show(tab)}
			{onkeydown}>{LABELS[tab]}</button
		>
	{/each}
</div>

<style>
	.job-detail-panel-toggle-bar {
		border-bottom: 1px solid var(--color-border);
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
