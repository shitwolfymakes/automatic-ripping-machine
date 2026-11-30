<script lang="ts">
	import { plural } from '$lib/utils/plural';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { untrack, type Snippet } from 'svelte';
	import type { MetadataCandidate } from '$lib/types/api.gen';
	import { candidateKey, mergeCandidate } from '$lib/match/match';
	import { MatchDetailsCache } from '../../stores/match-details.svelte';
	import MatchResultRow from './MatchResultRow.svelte';
	import MatchDetailPane from './MatchDetailPane.svelte';

	interface Props {
		results: MetadataCandidate[];
		query: string;
		providerLabel: string;
		canUse: boolean;
		useLabel: string;
		applying: boolean;
		onclose: () => void;
		onselect?: (c: MetadataCandidate, index: number) => void;
		onuse: (c: MetadataCandidate) => void;
		/** Rendered in the pane, given the selected row (details merged in). */
		children?: Snippet<[MetadataCandidate]>;
		/** Rendered under the results list (Load more). */
		footer?: Snippet;
	}

	let { results, query, providerLabel, canUse, useLabel, applying, onclose, onselect, onuse, children, footer }: Props =
		$props();

	let selectedIndex = $state(0);
	const cache = new MatchDetailsCache();

	let selectedRow = $derived(results[selectedIndex] ?? null);
	let selectedKey = $derived(selectedRow ? candidateKey(selectedRow) : null);
	let merged = $derived(selectedRow ? cache.merged(selectedRow) : null);

	// A new result list starts on its first row.
	$effect(() => {
		const list = results;
		untrack(() => {
			cache.reset();
			if (list.length) select(0);
		});
	});

	async function select(index: number) {
		const row = results[index];
		if (!row) return;
		selectedIndex = index;
		onselect?.(cache.merged(row), index);
		const found = await cache.load(row);
		// Report the details only if this row is still the one shown.
		if (found && selectedIndex === index && results[index] === row) onselect?.(mergeCandidate(row, found), index);
	}
</script>

<div class="match-picker">
	<div class="match-picker-body">
		<div class="match-picker-col">
			<div class="match-picker-head">
				<span class="match-picker-count"
					>{results.length} {plural(results.length, 'result', 'results')} for {query} on {providerLabel}</span
				>
				<button type="button" class="btn btn-icon" aria-label="Close results" title="Close results" onclick={onclose}>
					<Glyph name="x" class="h-4 w-4" />
				</button>
			</div>
			<div class="match-picker-list">
				{#each results as row, i (i)}
					<MatchResultRow candidate={row} selected={i === selectedIndex} onselect={() => select(i)} />
				{/each}
			</div>
			{@render footer?.()}
		</div>
		{#if merged && selectedKey}
			<div class="match-picker-pane">
				<MatchDetailPane
					candidate={merged}
					loading={!!cache.loading[selectedKey]}
					error={cache.errors[selectedKey] ?? null}
					{canUse}
					{useLabel}
					{applying}
					onuse={() => onuse(merged)}
				>
					{@render children?.(merged)}
				</MatchDetailPane>
			</div>
		{/if}
	</div>
</div>

<style>
	.match-picker {
		border: 1px solid var(--color-border);
		border-radius: var(--radius-lg);
	}
	.match-picker-head {
		display: flex;
		align-items: center;
		gap: 0.75rem;
		font-size: 0.75rem;
	}
	.match-picker-count {
		flex: 1;
		font-weight: 700;
		letter-spacing: 0.05em;
		text-transform: uppercase;
		color: var(--color-primary-text);
	}
	.match-picker-body {
		display: grid;
		grid-template-columns: minmax(0, 45%) minmax(0, 1fr);
	}
	/* the header, the results and Load more share one column beside the detail pane */
	.match-picker-col {
		display: flex;
		min-width: 0;
		flex-direction: column;
		gap: 0.5rem;
		border-right: 1px solid var(--color-border);
		padding: 0.5rem;
	}
	.match-picker-list {
		display: flex;
		max-height: 24rem;
		flex-direction: column;
		gap: 0.25rem;
		overflow-y: auto;
	}
	.match-picker-pane {
		padding: 0.75rem 1rem;
	}
	@media (max-width: 640px) {
		.match-picker-body {
			grid-template-columns: 1fr;
		}
		.match-picker-col {
			border-right: 0;
			border-bottom: 1px solid var(--color-border);
		}
	}
</style>
