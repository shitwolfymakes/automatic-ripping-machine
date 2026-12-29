<script lang="ts">
	import { errorMessage } from '$lib/utils/errors';
	import type { JobView, TrackView, ProviderRecordView, MetadataReleaseDetail } from '$lib/types/api.gen';
	import { searchMusicMetadata, fetchMusicDetail } from '$lib/api/jobs';
	import { matchIndicator } from '$lib/jobs/track-match';
	import { musicReleaseBody } from '$lib/jobs/resolve';
	import type { MusicSearchOpts } from '$lib/music/search';
	import { visibleTracksFor, discTotalSeconds, releaseTotalMs, pairTracks, releasePatchBody } from '$lib/music/release';
	import { appendCandidates } from '$lib/stores/metadata-search.svelte';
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

	let searching = $state(false);
	let results = $state<ProviderRecordView[]>([]);
	let searchError = $state<string | null>(null);
	// The search the listed results came from, its last page and whether the
	// provider has another, for "Load more".
	let searched: { q: string; opts: MusicSearchOpts } = { q: '', opts: {} };
	let page = 1;
	let hasMore = $state(false);
	let loadingMore = $state(false);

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
		searching = true;
		results = [];
		searched = { q, opts };
		page = 1;
		hasMore = false;
		searchError = null;
		loadError = null;
		detail = null;
		loadSeq++;
		loadingDetail = false;
		flips.clear();
		try {
			const resp = await searchMusicMetadata(q, opts);
			results = resp.candidates;
			hasMore = resp.has_more === true;
			if (resp.detail) searchError = resp.detail;
			else if (results.length === 0) searchError = 'No results found.';
		} catch (e) {
			searchError = errorMessage(e, 'Search failed');
		} finally {
			searching = false;
		}
	}

	async function handleLoadMore() {
		loadingMore = true;
		searchError = null;
		try {
			const resp = await searchMusicMetadata(searched.q, searched.opts, page + 1);
			page += 1;
			results = appendCandidates(results, resp.candidates);
			hasMore = resp.has_more === true && resp.candidates.length > 0;
		} catch (e) {
			searchError = errorMessage(e, 'Search failed');
		} finally {
			loadingMore = false;
		}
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
		{searching}
		locked={release.applying}
		onsearch={handleSearch}
	/>

	{#if searchError}
		<p class="music-search-meta">{searchError}</p>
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
		{#if hasMore}
			<LoadMoreButton loading={loadingMore} onclick={handleLoadMore} />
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
