<script lang="ts">
	import { errorMessage as toErrorMessage } from '$lib/utils/errors';
	import type { JobView, TrackView, ScanTitle } from '$lib/types/api.gen';
	import { updateTrack } from '$lib/api/jobs';
	import { trackToRow, scanTitleToRow, nonEpisode, factChips, type ReviewRow } from '$lib/jobs/review-rows';
	import { refIndexOf, summaryLine, toneClass, NOT_LISTED_LABEL } from '$lib/jobs/title-class';
	import { familiesOf, familyAnchor, groupTitles, titleSummary, type TitleFamily } from '$lib/jobs/title-groups';
	import { formatTrackDuration } from '$lib/utils/format';
	import { parseEpisodeNumber } from '$lib/jobs/track-edit';
	import { tickMeaning, tickTitle } from '$lib/jobs/rip-plan';
	import TrackTitleSearch from '../match/TrackTitleSearch.svelte';
	import TrackCategorySelect from './TrackCategorySelect.svelte';
	import TitleGroupTable from './TitleGroupTable.svelte';
	import TitleFamilyLine from './TitleFamilyLine.svelte';
	import { isAdmin } from '$lib/stores/auth';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { SvelteSet } from 'svelte/reactivity';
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
		onrefresh
	}: Props = $props();

	// Materialized tracks always win; scanned titles are the pre-rip fallback.
	let refIndex = $derived(refIndexOf(tracks));
	let rows = $derived(tracks.length ? tracks.map((t) => trackToRow(t, refIndex)) : scanTitles.map(scanTitleToRow));
	// A film's materialized titles sit in the feature, extras and not-content groups. A series keeps the one
	// table with its episode column: its kept titles with the decoys and copies of each folded under it, and
	// not content in a group of its own. A version set is a film's: an episode that the disc holds twice keeps
	// its own row, with its episode fields. A CD and the scanned titles keep the plain table.
	let grouped = $derived(isVideo && !isTv && tracks.length > 0);
	// Read only where `grouped` holds.
	let groups = $derived(groupTitles(tracks));
	let tvGroups = $derived(isVideo && isTv && tracks.length > 0 ? groupTitles(tracks) : []);
	let tvNotContent = $derived(tvGroups.find((g) => g.key === 'not-content' && g.kept.length > 0));
	// A family under an episode or extra keeps one of its titles; only one under the film chooses the film.
	let tvExtras = $derived(new Set(tvGroups.filter((g) => g.key === 'extras').flatMap((g) => g.families)));
	const isVersions = (f: TitleFamily) => f.kind === 'versions';
	let listed = $derived(
		tvGroups.length
			? tvGroups
					.filter((g) => g.key !== 'not-content')
					.flatMap((g) => [...g.kept, ...g.families.filter(isVersions).flatMap((f) => f.members)])
					.sort((a, b) => a.index - b.index)
					.map((t) => trackToRow(t, refIndex))
			: rows
	);
	let summary = $derived(summaryLine(titleSummary(groups)).join(' | '));

	const openSearchTrackIds = new SvelteSet<string>();
	let errorMessage = $state<string | null>(null);

	async function handleTrackFieldUpdate(
		trackId: string,
		field: 'episode_number' | 'episode_name' | 'excluded',
		value: number | string | boolean | null
	) {
		errorMessage = null;
		try {
			await updateTrack(job.id, trackId, { [field]: value });
			onrefresh?.();
		} catch (e) {
			errorMessage = `Failed to update track: ${toErrorMessage(e, 'Unknown error')}`;
		}
	}

	function handleEpisodeNumberInput(trackId: string, raw: string) {
		handleTrackFieldUpdate(trackId, 'episode_number', parseEpisodeNumber(raw));
	}

	function toggleTrackSearch(trackId: string) {
		if (!openSearchTrackIds.delete(trackId)) openSearchTrackIds.add(trackId);
	}

	function handleTrackTitleApply(trackId: string) {
		openSearchTrackIds.delete(trackId);
		onrefresh?.();
	}
</script>

{#snippet trackRow(row: ReviewRow)}
	{@const trackId = row.trackId}
	{@const track = tracks.find((t) => t.id === trackId)}
	<tr class="table-row">
		<td class="table-cell mono">{row.index}</td>
		<td
			class="table-cell {isVideo && trackId ? 'review-tracks-table-clickable' : ''}"
			onclick={() => {
				if (isVideo && trackId) toggleTrackSearch(trackId);
			}}
		>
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
			<!-- A video title's only: a disc image or a data dump of a video disc has no extras routing. -->
			{#if $isAdmin && track?.kind === 'video_title'}
				<div class="mt-1">
					<TrackCategorySelect jobId={job.id} {track} {isTv} onsaved={onrefresh} />
				</div>
			{/if}
		</td>
		{#if isTv}
			<td class="table-cell">
				{#if trackId && fileNames.get(trackId)}
					<!-- A session names the track: the generated name is the episode. -->
					<span class="mono review-tracks-table-generated" data-testid="track-generated-name"
						>{fileNames.get(trackId)}</span
					>
				{:else if trackId && nonEpisode(row)}
					<span class="chip chip-sm" data-testid="track-role">{nonEpisode(row)}</span>
				{:else if trackId}
					<div class="review-tracks-table-episode">
						<input
							type="text"
							value={row.episodeNumber ?? ''}
							onchange={(e) => handleEpisodeNumberInput(trackId, e.currentTarget.value)}
							placeholder="--"
							disabled={row.excluded}
							class="field-control review-tracks-table-episode-input"
						/>
						{#if row.episodeNumber != null && row.episodeName}
							<span class="review-tracks-table-episode-name" data-testid="track-episode-name">{row.episodeName}</span>
						{/if}
					</div>
				{:else}
					<span class="review-tracks-table-faint">-</span>
				{/if}
			</td>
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
					onchange={(e) => handleTrackFieldUpdate(track.id, 'excluded', !e.currentTarget.checked)}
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
					<span class="chip chip-sm {toneClass(row.classLabel)}" data-testid="track-class-label"
						>{row.classLabel.text}</span
					>
				</div>
			{/if}
		</td>
		{#if isVideo}
			<td class="table-cell">
				{#if trackId}
					<button
						type="button"
						onclick={() => toggleTrackSearch(trackId)}
						class="btn btn-icon review-tracks-table-search-btn"
						aria-pressed={openSearchTrackIds.has(trackId)}
						title={openSearchTrackIds.has(trackId) ? 'Close search' : 'Search title'}
					>
						<Glyph name="search" class="h-3.5 w-3.5" />
					</button>
				{/if}
			</td>
		{/if}
	</tr>
	{#if isVideo && trackId && track && openSearchTrackIds.has(trackId)}
		<tr>
			<td colspan="99" class="px-3 py-2">
				<TrackTitleSearch
					jobId={job.id}
					{track}
					mediaType={job.media_type}
					onapply={() => handleTrackTitleApply(trackId)}
					onclear={() => onrefresh?.()}
					onclose={() => toggleTrackSearch(trackId)}
				/>
			</td>
		</tr>
	{/if}
{/snippet}

{#snippet banners()}
	{#if titlesPending && tracks.length > 0}
		<p class="alert alert-info mb-2" data-testid="titles-pending">
			Groups are ready from the disc structure. Start rip unlocks when MakeMKV finishes its own list, and titles it
			leaves out then lose their tick box.
		</p>
	{/if}
{/snippet}

<div class="review-tracks-table-wrap">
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
	{:else if rows.length > 0}
		{@render banners()}
		<div>
			<h4 class="mb-2 review-tracks-table-heading">
				{tracks.length ? 'Tracks' : 'Scanned titles'} ({listed.length})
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
						{#each listed as row (row.trackId ?? `scan-${row.index}`)}
							{@render trackRow(row)}
							{#if tvGroups.length}
								{#each familiesOf(tvGroups, row.trackId).filter((f) => !isVersions(f)) as family (familyAnchor(family))}
									<tr>
										<td colspan="99" class="table-cell"
											><TitleFamilyLine
												{family}
												{job}
												{tracks}
												canEdit={$isAdmin}
												{onrefresh}
												inExtras={tvExtras.has(family)}
											/></td
										>
									</tr>
								{/each}
							{/if}
						{/each}
					</tbody>
				</table>
			</div>
			{#if tvNotContent}
				<div class="mt-4">
					<TitleGroupTable group={tvNotContent} {job} {tracks} canEdit={$isAdmin} {isTv} {onrefresh} />
				</div>
			{/if}
		</div>
	{:else}
		<p class="review-tracks-table-empty">No tracks yet.</p>
	{/if}
</div>

<style>
	.review-tracks-table-wrap {
		border-top: 1px solid var(--color-border);
		padding: 1rem;
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table-scroll) {
		border: 1px solid var(--color-border);
		border-radius: var(--radius-md);
	}
	/* cell padding is 0.75rem/0.375rem (0.5rem horizontally for the Episode column), between
	   table's own default padding and table-compact's - a custom override
	   rather than either preset */
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table) {
		font-size: 0.75rem;
		line-height: 1rem;
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table .table-header) {
		padding: 0.375rem 0.75rem;
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table .table-cell) {
		padding: 0.375rem 0.75rem;
	}
	.review-tracks-table-clickable {
		cursor: pointer;
	}
	.review-tracks-table-clickable:hover {
		background: var(--color-primary-tint-1);
	}
	.review-tracks-table-episode-input {
		width: 2.5rem;
		min-height: auto;
		padding: 0.125rem 0.25rem;
		text-align: center;
	}
	.review-tracks-table-episode {
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		min-width: 0;
	}
	.review-tracks-table-episode-name {
		font-size: 0.875rem;
		color: var(--color-text-secondary);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		max-width: 16rem;
	}
	.review-tracks-table-generated {
		font-size: 0.8125rem;
		color: var(--color-text);
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table-search-btn[aria-pressed='true']) {
		color: var(--color-primary);
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table-heading) {
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 600;
		color: var(--color-text-secondary);
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table-title) {
		font-weight: 500;
		color: var(--color-text-secondary);
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table-faint) {
		color: var(--color-text-faint);
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table-secondary) {
		color: var(--color-text-secondary);
	}
	/* shared with TitleGroupTable */
	.review-tracks-table-wrap :global(.review-tracks-table-muted) {
		color: var(--color-text-muted);
	}
	.review-tracks-table-empty {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-faint);
	}
</style>
