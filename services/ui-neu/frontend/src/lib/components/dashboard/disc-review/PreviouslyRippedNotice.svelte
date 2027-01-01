<script lang="ts">
	// The dashboard card's box around the earlier rip's line.
	import type { PreviousRipView } from '$lib/types/api.gen';
	import PreviouslyRippedDetail from './PreviouslyRippedDetail.svelte';

	interface Props {
		/** The earlier rip, or null when the detail has none. */
		previous: PreviousRipView | null;
		/** The card's first detail load is still running. */
		loading: boolean;
	}

	let { previous, loading }: Props = $props();
</script>

<div class="disc-review-widget-previous" data-testid="previously-ripped">
	<PreviouslyRippedDetail {previous} {loading} />
</div>

<style>
	/* mixed from text + surface rather than --color-surface-raised, which
	   most schemes leave unset */
	.disc-review-widget-previous {
		margin: var(--card-notice-top, 0) var(--card-inset, 1rem) var(--card-notice-bottom, 0.75rem);
		border-radius: var(--radius-md);
		border: 1px solid var(--color-border);
		background: color-mix(in srgb, var(--color-text) 4%, var(--color-surface));
		padding: 0.625rem 0.75rem;
		font-size: 0.875rem;
	}
	/* :global: the detail's link, rendered by PreviouslyRippedDetail */
	.disc-review-widget-previous :global(a) {
		font-weight: 600;
		color: var(--color-primary-text);
		text-decoration: underline;
	}
</style>
