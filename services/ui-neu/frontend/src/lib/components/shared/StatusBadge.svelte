<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { statusColor, statusHeadline, statusLabel } from '$lib/jobs/status-format';
	import type { IconName } from '$lib/ui/icons/icon-names';

	interface Props {
		status: string | null | undefined;
		/** hero: the job page's large badge, in full wording, with the icon of the work under way. */
		size?: 'sm' | 'hero';
	}

	let { status, size = 'sm' }: Props = $props();

	// The icon beside a hero badge while work runs: the loader spins until the
	// disc is being read, then the rip and transcode marks sit still.
	const HERO_ICON: Partial<Record<string, IconName>> = {
		created: 'loader',
		preparing: 'loader',
		ripping: 'rip',
		transcoding: 'transcode'
	};
	let hero = $derived(size === 'hero');
	let heroIcon = $derived(HERO_ICON[status?.toLowerCase() ?? '']);

	// statusColor() buckets the many backend status strings into the small
	// status-* vocabulary badge.css keys its [data-status] rules off; strip
	// the "status-" prefix to get the bare data-status token.
	let dataStatus = $derived(statusColor(status).replace(/^status-/, ''));
</script>

{#if hero}
	<span class="badge badge-status badge-hero" data-status={dataStatus}>
		{#if heroIcon}<Glyph name={heroIcon} class="h-4.5 w-4.5" />{/if}{statusHeadline(status)}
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
