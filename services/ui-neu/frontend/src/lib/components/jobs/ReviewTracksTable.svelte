<script lang="ts">
	import { errorMessage as toErrorMessage } from '$lib/utils/errors';
	import type { JobView, TrackView, ScanTitle } from '$lib/types/api.gen';
	import { updateTrack } from '$lib/api/jobs';
	import { trackToRow, scanTitleToRow, factChips, type ReviewRow } from '$lib/jobs/review-rows';
	import { refIndexOf, summaryLine, NOT_LISTED_LABEL } from '$lib/jobs/title-class';
	import { groupTitles, titleSummary } from '$lib/jobs/title-groups';
	import { formatTrackDuration } from '$lib/utils/format';
	import { tickMeaning, tickTitle } from '$lib/jobs/rip-plan';
	import TitleGroupTable from './TitleGroupTable.svelte';
	import SeriesTitlesTable from './SeriesTitlesTable.svelte';
	import TitleTables from './TitleTables.svelte';
	import TitlesPendingNote from './TitlesPendingNote.svelte';
	import { isAdmin } from '$lib/stores/auth';
	interface Props {
		job: JobView;
		tracks: TrackView[];
		scanTitles?: ScanTitle[];
		isVideo: boolean;
		isTv: boolean;
		isMusic: boolean;
		/** The generated file name per track id, when a session names them: shown as the episode. */
		fileNames?: Map<string, string>;
		/** MakeMKV is still reading its own title list: the groups come from the disc structure alone. */
		titlesPending?: boolean;
		onrefresh?: () => void;
		/** Draws the card's rule and padding around the titles; off where the page already frames them. */
		framed?: boolean;
	}
	let {
		job,
		tracks,
		scanTitles = [],
		isVideo,
		isTv,
		isMusic,
		fileNames = new Map(),
		titlesPending = false,
		onrefresh,
		framed = true
	}: Props = $props();

	// Materialized tracks always win; scanned titles are the pre-rip fallback.
	let refIndex = $derived(refIndexOf(tracks));
	let rows = $derived(tracks.length ? tracks.map((t) => trackToRow(t, refIndex)) : scanTitles.map(scanTitleToRow));
	// A film's materialized titles sit in the feature, extras and not-content groups, and a series' in
	// its one table with the episode column; a CD and the scanned titles keep the plain table.
	let grouped = $derived(isVideo && !isTv && tracks.length > 0);
	let series = $derived(isVideo && isTv && tracks.length > 0);
	let groups = $derived(grouped ? groupTitles(tracks) : []);
	let summary = $derived(grouped ? summaryLine(titleSummary(groups)).join(' | ') : '');

	let errorMessage = $state<string | null>(null);

	async function setExcluded(trackId: string, excluded: boolean) {
		errorMessage = null;
		try {
			await updateTrack(job.id, trackId, { excluded });
			onrefresh?.();
		} catch (e) {
			errorMessage = `Failed to update track: ${toErrorMessage(e, 'Unknown error')}`;
		}
	}
</script>

{#snippet trackRow(row: ReviewRow)}
	{@const trackId = row.trackId}
	{@const track = tracks.find((t) => t.id === trackId)}
	<tr class="table-row">
		<td class="table-cell mono">{row.index}</td>
		<td class="table-cell">
			{#if row.title}
				<div class="flex items-center gap-1.5">
					<span class="review-tracks-table-title">{row.title}</span>
					{#if row.year}
						<span class="review-tracks-table-faint">({row.year})</span>
					{/if}
				</div>
			{:else if trackId}
				<span class="review-tracks-table-faint"
					>{job.title || 'Untitled'}{#if job.year}
						({job.year}){/if}</span
				>
			{:else}
				<span class="review-tracks-table-faint">-</span>
			{/if}
			{#if trackId}
				<div class="flex flex-wrap items-center gap-1 mt-0.5">
					{#each factChips(row) as chip (chip.testid)}
						<span class="chip chip-sm chip-{chip.tone}" data-testid={chip.testid}>{chip.text}</span>
					{/each}
				</div>
			{/if}
		</td>
		{#if isTv}
			<td class="table-cell"><span class="review-tracks-table-faint">-</span></td>
		{/if}
		<td class="table-cell review-tracks-table-secondary">{formatTrackDuration(row.durationSeconds)}</td>
		<td class="table-cell mono review-tracks-table-secondary">{row.sizeLabel}</td>
		<td class="table-cell">
			{#if track && $isAdmin}
				{@const meaning = tickMeaning(track, job)}
				<input
					type="checkbox"
					aria-label="Include track {row.index}"
					checked={!row.excluded}
					onchange={(e) => setExcluded(track.id, !e.currentTarget.checked)}
					title={row.unrippable ? NOT_LISTED_LABEL : tickTitle(meaning)}
					disabled={meaning === 'not-ripped' || row.unrippable}
				/>
			{:else if trackId}
				<span class="review-tracks-table-faint">{row.excluded ? 'Excluded' : 'Included'}</span>
			{:else}
				<span class="review-tracks-table-faint">-</span>
			{/if}
		</td>
		<td class="table-cell mono review-tracks-table-muted">
			{row.sourceName}
			{#if row.classLabel}
				<div>
					<span class="chip chip-sm {row.classLabel.tone === 'info' ? 'chip-info' : ''}" data-testid="track-class-label"
						>{row.classLabel.text}</span
					>
				</div>
			{/if}
		</td>
		{#if isVideo}
			<td class="table-cell"></td>
		{/if}
	</tr>
{/snippet}

{#snippet banners()}
	{#if titlesPending && tracks.length > 0}
		<TitlesPendingNote />
	{/if}
{/snippet}

<div class={framed ? 'review-tracks-table-wrap' : ''}>
	<TitleTables>
		{#if errorMessage}
			<p class="field-error mb-2">{errorMessage}</p>
		{/if}
		{#if grouped}
			<p class="mb-2 review-tracks-table-muted" data-testid="title-summary">{summary}</p>
			{@render banners()}
			<div class="flex flex-col gap-4">
				{#each groups as group (group.key)}
					<TitleGroupTable {group} {job} {tracks} canEdit={$isAdmin} isTv={false} {onrefresh} />
				{/each}
			</div>
		{:else if series}
			{@render banners()}
			<SeriesTitlesTable {job} {tracks} canEdit={$isAdmin} {onrefresh} {fileNames} />
		{:else if rows.length > 0}
			{@render banners()}
			<div>
				<h4 class="mb-2 review-tracks-table-heading">
					{tracks.length ? 'Tracks' : 'Scanned titles'} ({rows.length})
				</h4>
				<div class="overflow-x-auto review-tracks-table-scroll">
					<table class="table review-tracks-table">
						<thead>
							<tr>
								<th class="table-header">#</th>
								<th class="table-header">{isMusic ? 'Name' : 'Title'}</th>
								{#if isTv}<th class="table-header">Episode</th>{/if}
								<th class="table-header">Length</th>
								<th class="table-header">Size</th>
								<th class="table-header">Include</th>
								<th class="table-header">Source</th>
								{#if isVideo}<th class="table-header w-8"></th>{/if}
							</tr>
						</thead>
						<tbody>
							{#each rows as row (row.trackId ?? `scan-${row.index}`)}
								{@render trackRow(row)}
							{/each}
						</tbody>
					</table>
				</div>
			</div>
		{:else}
			<p class="review-tracks-table-empty">No tracks yet.</p>
		{/if}
	</TitleTables>
</div>

<style>
	.review-tracks-table-wrap {
		border-top: 1px solid var(--color-border);
		padding: 1rem;
	}
	.review-tracks-table-empty {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-faint);
	}
</style>
