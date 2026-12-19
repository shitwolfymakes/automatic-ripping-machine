<script lang="ts">
	// Says over a job's titles whether the whole disc is ripped or only the ticked titles.
	import { modeBadge, type ModeJob } from '$lib/jobs/rip-mode';

	interface Props {
		job: ModeJob;
	}

	let { job }: Props = $props();

	let badge = $derived(modeBadge(job));
</script>

{#if badge}
	<span class="badge badge-sm badge-info" data-testid="rip-mode" title={badge.title}>{badge.text}</span>
{/if}
