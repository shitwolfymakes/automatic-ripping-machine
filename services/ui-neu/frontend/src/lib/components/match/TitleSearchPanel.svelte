<script module lang="ts">
	/** Where a selected row sits: its index and the results list it belongs to. */
	export interface SearchRowAt {
		row: number;
		list: number;
	}
</script>

<script lang="ts">
	// The standard title search: provider + title + IMDb ID form, the match
	// picker (list left, detail right) and "Load more". The caller says what
	// Use does with the chosen match (the job's resolve, a track's title).
	import type { Snippet } from 'svelte';
	import type { MetadataCandidate } from '$lib/types/api.gen';
	import { searchMetadata, fetchMediaDetail } from '$lib/api/jobs';
	import MatchPicker from './MatchPicker.svelte';
	import { searchProviders, keyedSources } from '$lib/stores/config';
	import { SEARCH_SOURCES, chooseSource, type SearchSource } from '$lib/settings/search-providers';
	import TitleSourcePicker from './title-search/TitleSourcePicker.svelte';
	import {
		MetadataSearch,
		IMDB_LOOKUP,
		appendCandidates,
		type SearchMessages
	} from '$lib/stores/metadata-search.svelte';

	interface Props {
		/** The search kind, and so the provider list. */
		searchType: 'movie' | 'tv';
		/** The title box's starting text. */
		initialQuery: string;
		canUse: boolean;
		useLabel: string;
		applying: boolean;
		/** Use was clicked on a (detail-merged) match. */
		onuse: (c: MetadataCandidate, at: SearchRowAt) => void;
		/** The results were closed or replaced, or another row was selected. */
		onreset: () => void;
		/** Rendered in the detail pane, given the selected row and where it sits. */
		detail: Snippet<[MetadataCandidate, SearchRowAt]>;
	}

	let { searchType, initialQuery, canUse, useLabel, applying, onuse, onreset, detail }: Props = $props();

	// Source picker: the provider for this search. Defaults to the Settings
	// choice for the search type (until the operator picks one); a type change
	// drops the pick. A keyed source without a saved key is disabled.
	let pickedSource = $state<SearchSource | null>(null);
	let sourceOptions = $derived(SEARCH_SOURCES[searchType]);
	let source = $derived(
		chooseSource(
			sourceOptions,
			pickedSource,
			searchType === 'tv' ? $searchProviders.tv : $searchProviders.movie,
			$keyedSources
		)
	);

	// The search type changed: the old pick and results belong to the other type.
	let lastSearchType: 'movie' | 'tv' | undefined;
	$effect(() => {
		const t = searchType;
		if (lastSearchType !== undefined && t !== lastSearchType) {
			pickedSource = null;
			closeResults();
			search.error = null;
		}
		lastSearchType = t;
	});

	let query = $state(initialQuery);
	let imdbInput = $state('');
	const search = new MetadataSearch();
	let results = $state<MetadataCandidate[]>([]);
	let listGen = $state(0);

	// The picker owns the selection; this only spots a row change.
	let selectedIndex = $state(-1);
	let at = $derived<SearchRowAt>({ row: selectedIndex, list: listGen });

	function handlePickerSelect(_c: MetadataCandidate, index: number) {
		if (index !== selectedIndex) onreset();
		selectedIndex = index;
	}

	// The search the listed results came from, set with them: the heading
	// names it, "Load more" pages it, and that is offered only while the form
	// still matches it. An IMDb ID lookup has no source to page.
	const NOT_SEARCHED: { query: string; source: SearchSource | undefined; provider: string } = {
		query: '',
		source: undefined,
		provider: ''
	};
	let searched = $state.raw(NOT_SEARCHED);
	let canLoadMore = $derived(search.hasMore && searched.query === query.trim() && searched.source === source);

	/** Closes the results; also for the caller, after it changed the track they were for. */
	export function closeResults() {
		search.reset();
		searched = NOT_SEARCHED;
		results = [];
		listGen++;
		selectedIndex = -1;
		onreset();
	}

	let providerLabel = $derived(sourceOptions.find((o) => o.id === source)?.label ?? '');

	const TEXT_SEARCH: SearchMessages = {
		empty: 'No results found. Try a different search term.',
		failed: 'Search failed'
	};

	async function handleSearch() {
		const imdb = imdbInput.trim();
		if (imdb) {
			// Direct IMDb ID lookup — skip search
			closeResults();
			await search.run(
				() => fetchMediaDetail(imdb),
				IMDB_LOOKUP,
				(found) => {
					results = found.slice(0, 1);
					searched = { ...NOT_SEARCHED, query: imdb };
				}
			);
			return;
		}
		if (!query.trim()) return;
		closeResults();
		const asked = { query: query.trim(), source, provider: providerLabel };
		await search.run(
			() => searchMetadata(asked.query, searchType, asked.source),
			TEXT_SEARCH,
			(found) => {
				results = found;
				searched = asked;
			}
		);
	}

	async function handleLoadMore() {
		const { query: q, source: s } = searched;
		await search.loadMore(
			(page) => searchMetadata(q, searchType, s, page),
			TEXT_SEARCH.failed,
			(found) => (results = appendCandidates(results, found))
		);
	}

	function handleSearchKeydown(e: KeyboardEvent) {
		if (e.key === 'Enter') handleSearch();
	}
</script>

<div class="stack">
	<!-- Search form -->
	<div class="flex flex-wrap gap-2">
		<div class="flex flex-1 title-search-min title-search-query">
			<TitleSourcePicker options={sourceOptions} {source} keyed={$keyedSources} onpick={(id) => (pickedSource = id)} />
			<input
				type="text"
				bind:value={query}
				onkeydown={handleSearchKeydown}
				onfocus={(e) => (e.target as HTMLInputElement).select()}
				placeholder="Title..."
				aria-label="Title"
				class="field-control flex-1"
			/>
		</div>
		<input
			type="text"
			bind:value={imdbInput}
			onkeydown={handleSearchKeydown}
			placeholder="IMDb ID (tt...)"
			class="field-control w-48"
		/>
		<button
			type="button"
			onclick={handleSearch}
			disabled={search.searching || (!query.trim() && !imdbInput.trim())}
			class="btn btn-primary"
		>
			{search.searching ? 'Searching...' : 'Search'}
		</button>
	</div>

	{#if search.error}
		{#if search.error.toLowerCase().includes('api key')}
			<div class="alert alert-warning">
				<p class="title-search-alert-title">{search.error}</p>
				<p class="mt-1 title-search-alert-hint">
					Configure API keys in <a href="/settings" class="title-search-alert-link">Settings</a>.
				</p>
			</div>
		{:else}
			<div class="flex items-center gap-3">
				<p class="field-help">{search.error}</p>
			</div>
		{/if}
	{/if}

	{#if results.length > 0}
		<MatchPicker
			{results}
			query={searched.query}
			providerLabel={searched.provider}
			{canUse}
			{useLabel}
			{applying}
			onclose={closeResults}
			onselect={handlePickerSelect}
			onuse={(c) => onuse(c, at)}
			{canLoadMore}
			loadingMore={search.loadingMore}
			onloadmore={handleLoadMore}
		>
			{#snippet children(current: MetadataCandidate)}
				{@render detail(current, at)}
			{/snippet}
		</MatchPicker>
	{/if}
</div>

<style>
	/* source picker joined to the title box as one control */
	.title-search-query > input {
		min-width: 0;
		margin-left: -1px;
		border-top-left-radius: 0;
		border-bottom-left-radius: 0;
	}
	.title-search-min {
		min-width: 200px;
	}
	.title-search-alert-title {
		font-weight: 500;
	}
	.title-search-alert-link {
		text-decoration: underline;
	}
	.title-search-alert-link:hover {
		text-decoration: none;
	}
	.title-search-alert-hint {
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-on-warning-soft);
	}
</style>
