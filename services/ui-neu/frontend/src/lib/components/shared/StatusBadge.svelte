<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { statusColor, statusHeadline, statusIcon, statusLabel } from '$lib/jobs/status-format';

	interface Props {
		status: string | null | undefined;
		/** hero: the job page's large badge, in full wording, with the status's icon before it. */
		size?: 'sm' | 'hero';
	}

	let { status, size = 'sm' }: Props = $props();

	let hero = $derived(size === 'hero');
	// The status map's icon, drawn at 26px beside the headline; the loader is the one that moves.
	let heroIcon = $derived(statusIcon(status));

	// statusColor() buckets the many backend status strings into the small
	// status-* vocabulary badge.css keys its [data-status] rules off; strip
	// the "status-" prefix to get the bare data-status token.
	let dataStatus = $derived(statusColor(status).replace(/^status-/, ''));
</script>

{#if hero}
	<span class="badge badge-status badge-hero" data-status={dataStatus}>
		{#if heroIcon}<Glyph name={heroIcon} class="h-6.5 w-6.5" />{/if}{statusHeadline(status)}
	</span>
{:else}
	<span class="badge badge-status status-badge" data-status={dataStatus}>
		{statusLabel(status)}
	</span>
{/if}

<style>
	/* the .badge block's horizontal padding (0.5rem) is tighter than this component's px-2.5 (0.625rem). */
	.status-badge {
		padding-left: 0.625rem;
		padding-right: 0.625rem;
	}
</style>
