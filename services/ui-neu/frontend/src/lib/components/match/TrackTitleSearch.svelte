<script lang="ts">
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import type { TrackView, MetadataCandidate, MediaType } from '$lib/types/api.gen';
	import { trackApplyBody } from '$lib/jobs/track-edit';
	import { EDITION_HELP } from '$lib/jobs/edition';
	import { searchMetadata, fetchMediaDetail, clearTrackTitle, updateTrack } from '$lib/api/jobs';
	import TrackSearchResults from './track-title-search/TrackSearchResults.svelte';
	import { isSeriesKind, resultsHeading } from '$lib/match/match';
	import {
		MetadataSearch,
		IMDB_LOOKUP,
		appendCandidates,
		type SearchMessages
	} from '$lib/stores/metadata-search.svelte';
	import LoadMoreButton from '$lib/components/shared/LoadMoreButton.svelte';
	import { searchProviders, keyedSources } from '$lib/stores/config';
	import { SEARCH_SOURCES, chooseSource, searchPlaceholder, type SearchSource } from '$lib/settings/search-providers';

	interface Props {
		jobId: string;
		track: TrackView;
		// The job's media type: the fallback for isSeries until a source or
		// the operator has set this title's role.
		mediaType?: MediaType | null;
		onapply?: () => void;
		onclear?: () => void;
		onclose?: () => void;
	}

	let { jobId, track, mediaType = null, onapply, onclear, onclose }: Props = $props();

	// The search box opens blank and nothing is searched until the operator asks.
	let query = $state('');
	let imdbInput = $state('');
	const search = new MetadataSearch();
	let results = $state<MetadataCandidate[]>([]);

	let detail = $state<MetadataCandidate | null>(null);

	let applying = $state(false);
	let clearing = $state(false);
	let feedback = $state<{ type: 'success' | 'error'; message: string } | null>(null);

	let isSeries = $derived(track.role != null ? track.role === 'episode' : mediaType === 'tv');
	let searchType = $derived<'movie' | 'tv'>(isSeries ? 'tv' : 'movie');
	let sourceOptions = $derived(SEARCH_SOURCES[searchType]);
	let source = $derived(chooseSource(sourceOptions, null, $searchProviders[searchType], $keyedSources));
	let providerLabel = $derived(sourceOptions.find((o) => o.id === source)?.label);

	// The search the listed results came from: set with them, so the heading
	// never names a search still on its way or one that failed. "Load more"
	// pages it, and is offered only while the query, type and provider still
	// match it.
	let searched = $state.raw<{
		query: string;
		type: 'movie' | 'tv';
		source: SearchSource | undefined;
		provider: string | undefined;
	}>({ query: '', type: 'movie', source: undefined, provider: undefined });
	let canLoadMore = $derived(
		search.hasMore && searched.query === query.trim() && searched.type === searchType && searched.source === source
	);

	// Match searches a provider; Manual sets the title by hand.
	type Mode = 'match' | 'manual';
	const MODES: { value: Mode; label: string }[] = [
		{ value: 'match', label: 'Match' },
		{ value: 'manual', label: 'Manual' }
	];
	let mode = $state<Mode>('match');

	// Editable fields populated from the selected candidate
	let editTitle = $state('');
	let editYear = $state('');
	let editType = $state<'movie' | 'series'>('movie');
	let editPosterUrl = $state('');
	let editEdition = $state('');
	// The episode fields, seeded from the track each time the editor opens. Apply sends them only when
	// the operator changed them, so a match that landed meanwhile is not wiped by a stale blank.
	let editEpisodeNum = $state('');
	let editEpisodeName = $state('');
	let seededEpisode = $state.raw({ num: '', name: '' });
	// What Apply sends; null while there is nothing to send.
	let applyBody = $derived(
		trackApplyBody(
			{ title: editTitle, year: editYear, type: editType, posterUrl: editPosterUrl, edition: editEdition },
			isSeries && episodeChanged() ? { episodeNumber: editEpisodeNum, episodeName: editEpisodeName } : null
		)
	);

	const TEXT_SEARCH: SearchMessages = { empty: 'No results found.', failed: 'Search failed' };
	function chooseMode(next: Mode) {
		if (next === mode) return;
		mode = next;
		detail = null;
		if (next === 'manual') openByHand();
	}

	function openByHand() {
		// An untitled series track takes the show's title and year: its title starts blank, and Apply then sends
		// the episode alone. Any other untitled track starts from its source's name.
		editTitle = track.title || (isSeries ? '' : (track.source_ref?.replace(/\.\w+$/, '') ?? ''));
		editYear = track.year != null ? String(track.year) : '';
		editType = isSeries ? 'series' : 'movie';
		editPosterUrl = '';
		editEdition = track.edition ?? '';
		seedEpisode();
	}

	function seedEpisode() {
		seededEpisode = {
			num: track.episode_number != null ? String(track.episode_number) : '',
			name: track.episode_name ?? ''
		};
		editEpisodeNum = seededEpisode.num;
		editEpisodeName = seededEpisode.name;
	}

	function episodeChanged() {
		return editEpisodeNum !== seededEpisode.num || editEpisodeName !== seededEpisode.name;
	}

	function closeEditor() {
		detail = null;
	}

	async function handleSearch() {
		const imdb = imdbInput.trim();
		if (imdb) {
			results = [];
			searched = { query: '', type: searchType, source: undefined, provider: undefined };
			search.reset();
			detail = null;
			await search.run(
				() => fetchMediaDetail(imdb),
				IMDB_LOOKUP,
				(found) => {
					if (found[0]) handleSelect(found[0]);
				}
			);
			return;
		}
		if (!query.trim()) return;
		detail = null;
		const asked = { query: query.trim(), type: searchType, source, provider: providerLabel };
		await search.run(
			() => searchMetadata(asked.query, asked.type, asked.source),
			TEXT_SEARCH,
			(found) => {
				results = found;
				searched = asked;
			}
		);
	}

	async function handleLoadMore() {
		const { query: q, type, source: s } = searched;
		await search.loadMore(
			(page) => searchMetadata(q, type, s, page),
			TEXT_SEARCH.failed,
			(found) => (results = appendCandidates(results, found))
		);
	}

	// Fills the edit fields once, when a result is opened, so a reload that
	// hands in a new track object leaves what the operator typed alone.
	function handleSelect(result: MetadataCandidate) {
		detail = result;
		editTitle = result.title;
		editYear = result.year != null ? String(result.year) : '';
		editType = isSeriesKind(result.kind) ? 'series' : 'movie';
		editPosterUrl = result.poster_url ?? '';
		editEdition = track.edition ?? '';
		seedEpisode();
	}

	async function applyFromDetail() {
		/* v8 ignore next -- the Apply button is disabled while there is nothing to send */
		if (!applyBody) return;
		applying = true;
		feedback = null;
		try {
			await updateTrack(jobId, track.id, applyBody);
			feedback = { type: 'success', message: 'Track title updated' };
			onapply?.();
		} catch (e) {
			feedback = { type: 'error', message: errorMessage(e, 'Update failed') };
		} finally {
			applying = false;
		}
	}

	async function handleClear() {
		clearing = true;
		feedback = null;
		try {
			await clearTrackTitle(jobId, track.id);
			feedback = { type: 'success', message: 'Reverted to job title' };
			detail = null;
			results = [];
			search.reset();
			onclear?.();
		} catch (e) {
			feedback = { type: 'error', message: errorMessage(e, 'Clear failed') };
		} finally {
			clearing = false;
		}
	}

	function handleSearchKeydown(e: KeyboardEvent) {
		if (e.key === 'Enter') handleSearch();
	}

	let editorOpen = $derived(mode === 'manual' || detail !== null);
</script>

<div class="stack-sm stack panel-section">
	<div class="flex items-center justify-between">
		<h5 class="eyebrow">
			Track {track.index} Title Override
		</h5>
		<div class="flex items-center gap-1.5">
			{#if track.title}
				<button
					type="button"
					onclick={handleClear}
					disabled={clearing}
					class="btn btn-warning track-title-search-action-btn"
				>
					{clearing ? 'Clearing...' : 'Clear Override'}
				</button>
			{/if}
			{#if onclose}
				<button type="button" onclick={onclose} title="Close" aria-label="Close" class="btn btn-icon">
					<Glyph name="x" class="h-4 w-4" />
				</button>
			{/if}
		</div>
	</div>

	<!-- Match or Manual, on its own row -->
	<div class="tabs tabs-pills" role="radiogroup" aria-label="Title source">
		{#each MODES as option (option.value)}
			<button
				type="button"
				role="radio"
				class="tabs-tab"
				aria-checked={mode === option.value}
				data-selected={mode === option.value}
				onclick={() => chooseMode(option.value)}>{option.label}</button
			>
		{/each}
	</div>

	{#if mode === 'match'}
		<div class="flex flex-wrap gap-1.5">
			<input
				type="text"
				bind:value={query}
				onkeydown={handleSearchKeydown}
				placeholder={searchPlaceholder(providerLabel)}
				aria-label="Search title"
				class="field-control flex-1 track-title-search-min"
			/>
			<input
				type="text"
				bind:value={imdbInput}
				onkeydown={handleSearchKeydown}
				placeholder="tt..."
				class="field-control w-28"
			/>
			<button
				type="button"
				onclick={handleSearch}
				disabled={search.searching || (!query.trim() && !imdbInput.trim())}
				class="btn btn-primary track-title-search-btn track-title-search-action-btn"
			>
				{search.searching ? '...' : 'Search'}
			</button>
		</div>

		{#if search.error}
			{#if search.error.toLowerCase().includes('api key')}
				<div class="alert alert-warning">
					<p>{search.error}</p>
					<p class="mt-0.5 track-title-search-alert-hint">
						Configure API keys in <a href="/settings" class="track-title-search-alert-link">Settings</a>.
					</p>
				</div>
			{:else}
				<div class="flex items-center gap-3">
					<p class="field-help">{search.error}</p>
				</div>
			{/if}
		{/if}

		{#if !detail && results.length > 0}
			<p class="eyebrow">{resultsHeading(results.length, searched.query, null, searched.provider)}</p>
			<TrackSearchResults {results} onselect={handleSelect} />
			{#if canLoadMore}
				<LoadMoreButton loading={search.loadingMore} onclick={handleLoadMore} />
			{/if}
		{/if}
	{/if}

	<!-- The outcome line sits in the editor's Apply row while it is open, here otherwise -->
	{#if !editorOpen && feedback}
		<p class="track-title-search-feedback" data-tone={feedback.type}>{feedback.message}</p>
	{/if}

	{#if editorOpen}
		<div class="stack-sm stack">
			<div class="grid grid-cols-2 gap-2">
				<label class="field col-span-2">
					<span class="field-label track-title-search-tiny-label">Title</span>
					<input type="text" bind:value={editTitle} />
				</label>
				<label class="field">
					<span class="field-label track-title-search-tiny-label">Year</span>
					<input type="text" bind:value={editYear} />
				</label>
				<label class="field">
					<span class="field-label track-title-search-tiny-label">Type</span>
					<select bind:value={editType}>
						<option value="movie">Movie</option>
						<option value="series">Series</option>
					</select>
				</label>
				<label class="field col-span-2">
					<span class="field-label track-title-search-tiny-label">Poster URL</span>
					<input type="text" bind:value={editPosterUrl} placeholder="https://..." />
				</label>
				<div class="field col-span-2">
					<label class="field">
						<span class="field-label track-title-search-tiny-label">Edition</span>
						<input type="text" bind:value={editEdition} aria-describedby="edition-help-{track.id}" />
					</label>
					<span id="edition-help-{track.id}" class="field-help">{EDITION_HELP}</span>
				</div>
				{#if isSeries}
					<label class="field">
						<span class="field-label track-title-search-tiny-label">Episode</span>
						<input type="text" bind:value={editEpisodeNum} placeholder="Episode #" />
					</label>
					<label class="field">
						<span class="field-label track-title-search-tiny-label">Episode name</span>
						<input type="text" bind:value={editEpisodeName} placeholder="Episode name" />
					</label>
				{/if}
			</div>
			<div class="flex flex-wrap items-center gap-2">
				<button
					type="button"
					onclick={applyFromDetail}
					disabled={applying || !applyBody}
					class="btn track-title-search-success-btn track-title-search-action-btn"
				>
					{applying ? 'Applying...' : 'Apply'}
				</button>
				{#if !applyBody}
					<span class="field-help"
						>{isSeries ? 'Add a title or change the episode to apply.' : 'Add a title to apply.'}</span
					>
				{/if}
				{#if detail && results.length > 0}
					<button type="button" onclick={closeEditor} class="btn btn-ghost track-title-search-back-btn"> Back </button>
				{/if}
				{#if feedback}
					<span class="track-title-search-feedback" data-tone={feedback.type}>{feedback.message}</span>
				{/if}
			</div>
		</div>
	{/if}
</div>

<style>
	.track-title-search-min {
		min-width: 150px;
	}
	/* the search button had a fixed width to keep the row stable between its
	   'Search'/'...' label states */
	.track-title-search-btn {
		width: 62px;
		justify-content: center;
	}
	/* the buttons are 0.5rem/0.25rem padding with text-xs (12px/16px) -
	   .btn-sm's own padding (0.75rem/0.25rem) and line-height (inherited
	   1.25rem) both differ */
	.track-title-search-action-btn {
		min-height: auto;
		padding: 0.25rem 0.5rem;
		font-size: 0.75rem;
		line-height: 1rem;
		border: 0;
	}
	.btn-warning.track-title-search-action-btn {
		box-shadow: 0 0 0 1px color-mix(in srgb, var(--color-warning) 30%, transparent);
	}
	.track-title-search-back-btn {
		min-height: auto;
		padding: 0.25rem 0.5rem;
		font-size: 0.75rem;
		line-height: 1rem;
		border: 0;
	}
	.track-title-search-tiny-label {
		font-size: 10px;
		line-height: normal;
	}
	.track-title-search-alert-hint {
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-on-warning-soft);
	}
	.track-title-search-alert-link {
		text-decoration: underline;
	}
	.track-title-search-alert-link:hover {
		text-decoration: none;
	}
	.track-title-search-success-btn {
		border: 0;
		background: var(--color-success);
		color: var(--color-on-primary);
	}
	.track-title-search-success-btn:hover {
		filter: brightness(0.9);
	}
	.track-title-search-feedback {
		font-size: 0.75rem;
		line-height: 1rem;
	}
	.track-title-search-feedback[data-tone='success'] {
		color: var(--color-success);
	}
	.track-title-search-feedback[data-tone='error'] {
		color: var(--color-danger);
	}
</style>
