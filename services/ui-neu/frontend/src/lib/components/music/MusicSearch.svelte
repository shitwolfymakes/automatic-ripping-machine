<script lang="ts">
	import { errorMessage } from '$lib/utils/errors';
	import type { JobView, TrackView, ProviderRecordView, MetadataReleaseDetail } from '$lib/types/api.gen';
	import { searchMusicMetadata, fetchMusicDetail } from '$lib/api/jobs';
	import { matchIndicator } from '$lib/jobs/track-match';
	import { musicReleaseBody } from '$lib/jobs/resolve';
	import type { MusicSearchOpts } from '$lib/music/search';
	import { visibleTracksFor, discTotalSeconds, releaseTotalMs, pairTracks, releasePatchBody } from '$lib/music/release';
	import { MetadataSearch, appendCandidates, type SearchMessages } from '$lib/stores/metadata-search.svelte';
	import { MusicFlipCards } from '$lib/stores/music-flip-cards.svelte';
	import { MusicReleaseApply } from '$lib/stores/music-release-apply.svelte';
	import { MusicReleaseFields } from '$lib/stores/music-release-fields.svelte';
	import MusicReleaseDetail from './music-search/MusicReleaseDetail.svelte';
	import MusicSearchForm from './music-search/MusicSearchForm.svelte';
	import MusicResultCard from './music-search/MusicResultCard.svelte';
	import LoadMoreButton from '$lib/components/shared/LoadMoreButton.svelte';

	interface Props {
		job: JobView;
		discTracks: TrackView[];
		onapply?: () => void;
	}
	let { job, discTracks, onapply }: Props = $props();

	// The request's progress, its line and the paging, as for the title searches.
	const search = new MetadataSearch();
	let results = $state<ProviderRecordView[]>([]);
	// The search the listed results came from; "Load more" pages it.
	let searched: { q: string; opts: MusicSearchOpts } = { q: '', opts: {} };
	const RELEASE_SEARCH: SearchMessages = { empty: 'No results found.', failed: 'Search failed' };

	let detail = $state<MetadataReleaseDetail | null>(null);
	let loadingDetail = $state(false);
	// A failed release load, shown with the results it was opened from.
	let loadError = $state<string | null>(null);
	// Counts release loads. A load that lands after a later click or a search
	// is dropped, so it can never replace the release the user went on with.
	let loadSeq = 0;

	// Cards flipped to show their tracklist on the back face.
	const flips = new MusicFlipCards();
	const fields = new MusicReleaseFields(job);

	const release = new MusicReleaseApply();

	$effect(() => {
		release.reset();
		if (detail) fields.seed(detail);
	});

	let visibleTracks = $derived(visibleTracksFor(detail, job.disc_number));

	async function handleSearch(q: string, opts: MusicSearchOpts) {
		// A search clears the open release, so it waits for a running apply, whose
		// outcome would otherwise show under whatever release is opened next.
		if (release.applying) return;
		results = [];
		searched = { q, opts };
		loadError = null;
		detail = null;
		loadSeq++;
		loadingDetail = false;
		flips.clear();
		await search.run(
			() => searchMusicMetadata(q, opts),
			RELEASE_SEARCH,
			(found) => (results = found)
		);
	}

	async function handleLoadMore() {
		const { q, opts } = searched;
		await search.loadMore(
			(page) => searchMusicMetadata(q, opts, page),
			RELEASE_SEARCH.failed,
			(found) => (results = appendCandidates(results, found))
		);
	}

	async function openDetail(c: ProviderRecordView) {
		if (!c.provider_id) return;
		const seq = ++loadSeq;
		loadingDetail = true;
		loadError = null;
		release.feedback = null;
		try {
			const loaded = await fetchMusicDetail(c.provider_id);
			if (seq === loadSeq) detail = loaded;
		} catch (e) {
			if (seq === loadSeq) loadError = errorMessage(e, 'Load failed');
		} finally {
			if (seq === loadSeq) loadingDetail = false;
		}
	}

	let discTotalSec = $derived(discTotalSeconds(discTracks));
	let mbTotalMs = $derived(releaseTotalMs(visibleTracks));

	let audioDiscTracks = $derived(discTracks.filter((t) => t.kind === 'audio_track'));
	let trackMapping = $derived(pairTracks(audioDiscTracks, visibleTracks));

	async function applyRelease() {
		if (!fields.album.trim() || !detail) return;
		return release.apply(
			{
				jobId: job.id,
				totalMismatch: discTracks.length > 0 && matchIndicator(mbTotalMs, discTotalSec) === 'mismatch',
				needsMapping: audioDiscTracks.length > 0 && visibleTracks.length > 0,
				resolveBody: musicReleaseBody(fields, visibleTracks, detail.genres),
				// Persist the release cover + any track-title mappings in one PATCH so
				// the cover art shows on the job's cards/rows (resolve doesn't set it).
				// Built now, from the release being applied.
				patchBody: releasePatchBody(detail.poster_url ?? null, trackMapping)
			},
			onapply
		);
	}
</script>

<div class="stack">
	<MusicSearchForm
		{job}
		discTrackCount={discTracks.length}
		searching={search.searching}
		locked={release.applying}
		onsearch={handleSearch}
	/>

	{#if search.error}
		<p class="music-search-meta">{search.error}</p>
	{/if}

	{#if loadError}
		<p class="music-search-meta">{loadError}</p>
	{/if}

	<!-- Results grid -->
	{#if !detail && results.length > 0}
		<div class="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
			{#each results as c, i (i)}
				{@const flipKey = c.provider_id ?? ''}
				{@const flipData = flips.get(flipKey)}
				{@const isFlipped = flips.isFlipped(flipKey)}
				<MusicResultCard
					candidate={c}
					{flipData}
					flipped={isFlipped}
					{discTracks}
					onopen={() => openDetail(c)}
					onflip={() => flips.toggle(c)}
				/>
			{/each}
		</div>
		{#if search.hasMore}
			<LoadMoreButton loading={search.loadingMore} onclick={handleLoadMore} />
		{/if}
	{/if}

	<!-- Detail / apply -->
	{#if loadingDetail}
		<p class="music-search-meta">Loading...</p>
	{:else if detail}
		<MusicReleaseDetail
			{detail}
			{discTracks}
			tracks={visibleTracks}
			pairs={trackMapping}
			{mbTotalMs}
			{discTotalSec}
			{fields}
			{release}
			onback={() => (detail = null)}
			onapply={applyRelease}
		/>
	{/if}
</div>

<style>
	.music-search-meta {
		font-size: 0.75rem;
		line-height: 1rem;
		color: var(--color-text-muted);
	}
</style>
