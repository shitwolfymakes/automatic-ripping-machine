<script lang="ts">
	import { plural } from '$lib/utils/plural';
	import { untrack, type Snippet } from 'svelte';
	import type { ProviderRecordView } from '$lib/types/api.gen';
	import { candidateKey, mergeCandidate } from '$lib/match/match';
	import { MatchDetailsCache } from '../../stores/match-details.svelte';
	import MatchResultRow from './MatchResultRow.svelte';
	import MatchDetailPane from './MatchDetailPane.svelte';
	import CloseButton from '$lib/components/shared/CloseButton.svelte';
	import LoadMoreButton from '$lib/components/shared/LoadMoreButton.svelte';

	interface Props {
		results: ProviderRecordView[];
		query: string;
		providerLabel: string;
		canUse: boolean;
		useLabel: string;
		applying: boolean;
		onclose: () => void;
		onselect?: (c: ProviderRecordView, index: number) => void;
		onuse: (c: ProviderRecordView) => void;
		/** Rendered in the pane, given the selected row (details merged in). */
		children?: Snippet<[ProviderRecordView]>;
		/** The provider has a next page for this search: "Load more" ends the list. */
		canLoadMore: boolean;
		/** The next page is being fetched. */
		loadingMore: boolean;
		onloadmore: () => void;
	}

	let {
		results,
		query,
		providerLabel,
		canUse,
		useLabel,
		applying,
		onclose,
		onselect,
		onuse,
		children,
		canLoadMore,
		loadingMore,
		onloadmore
	}: Props = $props();

	let selectedIndex = $state(0);
	const cache = new MatchDetailsCache();

	let selectedRow = $derived(results[selectedIndex] ?? null);
	let selectedKey = $derived(selectedRow ? candidateKey(selectedRow) : null);
	let merged = $derived(selectedRow ? cache.merged(selectedRow) : null);

	// A new result list starts on its first row; a list that only grew (a
	// loaded page appended to the rows shown) keeps the selection.
	let shown: ProviderRecordView[] = [];
	$effect(() => {
		const list = results;
		untrack(() => {
			const appended = shown.length > 0 && shown.every((row, i) => list[i] === row);
			shown = list;
			if (appended) return;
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
	<div class="match-picker-head">
		<span class="match-picker-count"
			>{results.length}
			{plural(results.length, 'result', 'results')} for {query} on {providerLabel}</span
		>
		<CloseButton label="Close results" onclick={onclose} />
	</div>
	<div class="match-picker-body">
		<div class="match-picker-list">
			{#each results as row, i (i)}
				<MatchResultRow candidate={row} selected={i === selectedIndex} onselect={() => select(i)} />
			{/each}
			{#if canLoadMore}
				<LoadMoreButton loading={loadingMore} onclick={onloadmore} />
			{/if}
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
		flex-wrap: wrap;
		align-items: center;
		gap: 0.75rem;
		border-bottom: 1px solid var(--color-border);
		padding: 0.5rem 0.75rem;
		font-size: 0.75rem;
	}
	.match-picker-count {
		flex: 1;
		font-weight: 700;
		color: var(--color-primary-text);
	}
	.match-picker-body {
		display: grid;
		grid-template-columns: minmax(0, 45%) minmax(0, 1fr);
	}
	.match-picker-list {
		display: flex;
		max-height: 24rem;
		flex-direction: column;
		gap: 0.25rem;
		overflow-y: auto;
		border-right: 1px solid var(--color-border);
		padding: 0.5rem;
	}
	.match-picker-pane {
		padding: 0.75rem 1rem;
	}
	@media (max-width: 640px) {
		.match-picker-body {
			grid-template-columns: 1fr;
		}
		.match-picker-list {
			border-right: 0;
			border-bottom: 1px solid var(--color-border);
		}
	}
</style>
