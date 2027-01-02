<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { plural } from '$lib/utils/plural';
	import { transcoderEnabled } from '$lib/stores/config';

	interface Props {
		drivesOnline: number | null;
		armOnline: boolean;
		transcoderOnline: boolean;
	}
	let { drivesOnline, armOnline, transcoderOnline }: Props = $props();
</script>

<section>
	<div class="panel empty-dashboard-panel">
		<Glyph name="disc" class="empty-dashboard-icon mx-auto" />
		<p class="empty-dashboard-title">
			{$transcoderEnabled ? 'No active rips or transcodes' : 'No active rips'}
		</p>
		<p class="empty-dashboard-hint">
			Insert a disc to get started - {drivesOnline}
			{plural(drivesOnline ?? 0, 'drive')} online{#if !armOnline}, ARM offline{/if}{#if $transcoderEnabled && !transcoderOnline},
				transcoder offline{/if}
		</p>
	</div>
</section>

<style>
	.empty-dashboard-panel {
		padding: 1.5rem;
		text-align: center;
	}
	/* :global: the class lands on the svg element Glyph renders, a child component's markup, not an element in this template. */
	:global(.empty-dashboard-icon) {
		width: 3rem;
		height: 3rem;
		color: var(--color-text-faint);
	}
	.empty-dashboard-title {
		margin-top: 0.75rem;
		font-size: 0.875rem;
		font-weight: 500;
		color: var(--color-text-muted);
	}
	.empty-dashboard-hint {
		margin-top: 0.25rem;
		font-size: 0.75rem;
		color: var(--color-text-faint);
	}
</style>
