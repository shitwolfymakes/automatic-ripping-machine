<script lang="ts">
	// A titled, collapsible panel holding one edge-to-edge table: the groups of
	// the System tab's Environment section and its summary. Starts open.
	import type { Snippet } from 'svelte';

	interface Props {
		name: string;
		/** Shown at the right of the header, e.g. how many rows the table has. */
		count?: number;
		testid?: string;
		/** The table's content: its thead and tbody. */
		children: Snippet;
	}

	let { name, count, testid, children }: Props = $props();
	let collapsed = $state(false);
</script>

<div class="panel table-group" data-testid={testid}>
	<button
		type="button"
		class="table-group-toggle"
		aria-expanded={!collapsed}
		onclick={() => {
			collapsed = !collapsed;
		}}
	>
		<span>{name}</span>
		{#if count !== undefined}
			<span class="table-group-count">{count}</span>
		{/if}
	</button>
	{#if !collapsed}
		<div class="overflow-x-auto">
			<table class="table">
				{@render children()}
			</table>
		</div>
	{/if}
</div>

<style>
	.table-group {
		padding: 0;
		overflow: hidden;
	}
	.table-group-toggle {
		display: flex;
		width: 100%;
		align-items: center;
		justify-content: space-between;
		padding: 0.75rem 1rem;
		font-weight: 600;
		color: var(--color-text);
		background: transparent;
		border: 0;
		cursor: pointer;
	}
	.table-group-count {
		font-size: 0.75rem;
		color: var(--color-text-muted);
	}
</style>
