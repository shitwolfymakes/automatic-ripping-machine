<script lang="ts">
	// The Match episodes tab's status line: what the panel is doing, the
	// source on screen and its standing, and how many tracks are placed.
	// The panel's action buttons pass in as `actions`.
	import type { Snippet } from 'svelte';
	import type { PanelState } from '../../episodes/episode-model';

	interface Props {
		view: PanelState;
		/** The first load is still running. */
		loading: boolean;
		sourceLabel: string | null;
		/** The rows are shown, so the placed count is too. */
		showCount: boolean;
		placed: number;
		total: number;
		/** The source matched this very disc (the disc map), so its placements are exact. */
		exact?: boolean;
		/** The source is pinned for this job. */
		pinned?: boolean;
		/** Unpins it, back to the settings order; absent hides Unpin. */
		onunpin?: () => void;
		/** An unpin is running. */
		unpinning?: boolean;
		actions: Snippet;
	}
	let {
		view,
		loading,
		sourceLabel,
		showCount,
		placed,
		total,
		exact = false,
		pinned = false,
		onunpin,
		unpinning = false,
		actions
	}: Props = $props();
</script>

<div class="episode-panel-status" role="status">
	<span class="eyebrow">Episodes</span>
	{#if view === 'matching'}
		<span class="episode-panel-text">Matching episodes...</span>
	{:else if loading}
		<span class="episode-panel-text">Loading episodes...</span>
	{:else}
		{#if sourceLabel}<span class="chip chip-sm chip-info">{sourceLabel}</span>{/if}
		{#if sourceLabel && pinned}
			<span class="chip chip-sm">pinned for this job</span>
			{#if onunpin}
				<button type="button" class="btn btn-link btn-sm" disabled={unpinning} onclick={onunpin}
					>{unpinning ? 'Unpinning...' : 'Unpin'}</button
				>
			{/if}
		{/if}
		{#if view === 'unsure'}
			<span class="chip chip-sm chip-warning">Guess</span>
		{:else if view === 'nomatch'}
			<span class="chip chip-sm">No match</span>
		{/if}
		{#if showCount}
			<span class="episode-panel-count">{placed} of {total} tracks placed{exact ? ', exact disc match' : ''}</span>
		{/if}
	{/if}
	<span class="episode-panel-status-actions">
		{@render actions()}
	</span>
</div>

<style>
	.episode-panel-status {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
	}
	.episode-panel-status-actions {
		display: flex;
		gap: 0.5rem;
		margin-left: auto;
	}
	.episode-panel-count,
	.episode-panel-text {
		font-size: 0.875rem;
		color: var(--color-text-secondary);
	}
</style>
