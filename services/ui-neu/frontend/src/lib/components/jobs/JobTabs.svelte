<script lang="ts">
	import type { JobView } from '$lib/types/api.gen';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import type { IconName } from '$lib/ui/icons/icon-names';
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

	const ICONS: Record<JobTab, IconName> = {
		disc: 'disc',
		title: 'search',
		episodes: 'list-video',
		metadata: 'metadata',
		log: 'terminal'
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

<div class="tabs tabs-folder" role="tablist" aria-label="Job sections">
	{#each tabs as tab (tab)}
		<button
			type="button"
			role="tab"
			id={jobTabId(tab)}
			class="tabs-tab"
			aria-selected={active === tab}
			aria-controls={JOB_TABPANEL_ID}
			tabindex={active === tab ? 0 : -1}
			onclick={() => panels.show(tab)}
			{onkeydown}><Glyph name={ICONS[tab]} class="tabs-tab-icon" />{LABELS[tab]}</button
		>
	{/each}
</div>
