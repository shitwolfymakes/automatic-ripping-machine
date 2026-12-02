<script lang="ts">
	// One lane of the transcode concurrency layout: its title over its body,
	// with the lane's colour from the stacked bar as a left accent.
	import type { Snippet } from 'svelte';
	import { LANE_COLORS } from '$lib/settings/concurrency-lanes';

	interface Props {
		lane: keyof typeof LANE_COLORS;
		title: string;
		children: Snippet;
	}
	let { lane, title, children }: Props = $props();
</script>

<div
	class="concurrency-lane stack stack-sm"
	style:--lane-color={LANE_COLORS[lane]}
	data-testid="concurrency-lane-{lane}"
>
	<h4 class="concurrency-lane-title">{title}</h4>
	{@render children()}
</div>

<style>
	.concurrency-lane {
		border-left: 3px solid var(--lane-color);
		padding-left: 0.75rem;
	}
	.concurrency-lane-title {
		font-size: 0.875rem;
		font-weight: 600;
		color: var(--color-text);
	}
</style>
