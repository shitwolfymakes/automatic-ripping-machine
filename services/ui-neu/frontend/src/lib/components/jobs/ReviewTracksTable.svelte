<script lang="ts">
	import { errorMessage as toErrorMessage } from '$lib/utils/errors';
	import type { JobView, TrackView, ScanTitle } from '$lib/types/api.gen';
	import { updateTrack } from '$lib/api/jobs';
	import { trackToRow, scanTitleToRow, nonEpisode, categoryText, type ReviewRow } from '$lib/jobs/review-rows';
	import {
		DECOY_GROUP_MIN,
		decoyGroupText,
		groupDecoys,
		isDecoyGroup,
		refIndexOf,
		refText,
		UNRIPPABLE_LABEL
	} from '$lib/jobs/title-class';
	import { groupVersions, isVersionSet, versionSummary } from '$lib/jobs/version-sets';
	import { formatTrackDuration } from '$lib/utils/format';
	import { parseEpisodeNumber } from '$lib/jobs/track-edit';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import { ripPlanLine, ripPlanSummary, tickMeaning, tickTitle } from '$lib/jobs/rip-plan';
	import TrackTitleSearch from '../match/TrackTitleSearch.svelte';
	import TrackCategorySelect from './TrackCategorySelect.svelte';
	import VersionSetChoice from './VersionSetChoice.svelte';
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
		onrefresh?: () => void;
	}
	let { job, tracks, scanTitles = [], isVideo, isTv, isMusic, fileNames = new Map(), onrefresh }: Props = $props();

	// Materialized tracks always win; scanned titles are the pre-rip fallback.
	let refIndex = $derived(refIndexOf(tracks));
	let rows = $derived(tracks.length ? tracks.map((t) => trackToRow(t, refIndex)) : scanTitles.map(scanTitleToRow));
	let items = $derived(groupVersions(groupDecoys(rows, DECOY_GROUP_MIN)));

	// Which decoy groups are expanded, by the ref they copy.
	let openDecoyGroups = $state<Set<string>>(new Set());
	// Which version sets are expanded, by the ref of their pick.
	let openVersionSets = $state<Set<string>>(new Set());

	let plan = $derived(ripPlanSummary(tracks, job));

	let openSearchTrackIds = $state<Set<string>>(new Set());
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
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- copy-on-write; reassigning the $state variable triggers updates
		const next = new Set(openSearchTrackIds);
		if (next.has(trackId)) next.delete(trackId);
		else next.add(trackId);
		openSearchTrackIds = next;
	}

	function toggleDecoyGroup(key: string) {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- copy-on-write; reassigning the $state variable triggers updates
		const next = new Set(openDecoyGroups);
		if (next.has(key)) next.delete(key);
		else next.add(key);
		openDecoyGroups = next;
	}

	function toggleVersionSet(ref: string) {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- copy-on-write; reassigning the $state variable triggers updates
		const next = new Set(openVersionSets);
		if (next.has(ref)) next.delete(ref);
		else next.add(ref);
		openVersionSets = next;
	}

	function handleTrackTitleApply(trackId: string) {
		openSearchTrackIds = new Set([...openSearchTrackIds].filter((id) => id !== trackId));
		onrefresh?.();
	}
</script>

{#snippet trackRow(row: ReviewRow)}
	{@const trackId = row.trackId}
	{@const track = tracks.find((t) => t.id === trackId)}
	<tr class="table-row" data-disabled={row.excluded}>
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
					{#if categoryText(row, isTv)}
						<span class="chip chip-sm" data-testid="track-feature-label">{categoryText(row, isTv)}</span>
					{/if}
					{#if row.angle && !row.classLabel}
						<span class="chip chip-sm chip-info" data-testid="track-angle">Angle {row.angle}</span>
					{/if}
					{#if row.stereo3d}
						<span class="chip chip-sm chip-info" data-testid="track-3d">3D</span>
					{/if}
					{#if row.unrippable}
						<span class="chip chip-sm chip-warning" data-testid="track-unrippable">{UNRIPPABLE_LABEL}</span>
					{/if}
				</div>
			{/if}
			{#if track && $isAdmin && isVideo}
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
					title={row.unrippable ? UNRIPPABLE_LABEL : tickTitle(meaning)}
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
			<td class="table-cell">
				{#if trackId}
					<button
						type="button"
						onclick={() => toggleTrackSearch(trackId)}
						class="btn btn-icon review-tracks-table-search-btn"
						aria-pressed={openSearchTrackIds.has(trackId)}
						title={openSearchTrackIds.has(trackId) ? 'Close search' : 'Search title'}
					>
						<svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
							<circle cx="11" cy="11" r="8" /><path d="m21 21-4.35-4.35" />
						</svg>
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

<div class="review-tracks-table-wrap">
	{#if errorMessage}
		<p class="field-error mb-2">{errorMessage}</p>
	{/if}
	{#if rows.length > 0}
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
						{#each items as item (isDecoyGroup(item) ? `decoys-${item.ref}` : isVersionSet(item) ? `versions-${item.pickRef}` : (item.trackId ?? `scan-${item.index}`))}
							{#if isVersionSet(item)}
								{@const summary = versionSummary(item)}
								<tr class="table-row">
									<td colspan="99" class="table-cell">
										<button
											type="button"
											class="btn btn-ghost btn-sm"
											aria-expanded={openVersionSets.has(item.pickRef)}
											aria-label={summary}
											onclick={() => toggleVersionSet(item.pickRef)}
										>
											<Glyph name="chevron-right" class="chevron" />
											{summary}
										</button>
									</td>
								</tr>
								{#if openVersionSets.has(item.pickRef)}
									<tr>
										<td colspan="99" class="table-cell">
											<VersionSetChoice {job} set={item} {tracks} canEdit={$isAdmin} {onrefresh} />
										</td>
									</tr>
								{/if}
							{:else if isDecoyGroup(item)}
								{@const key = String(item.ref)}
								{@const text = decoyGroupText(
									item.members.length,
									item.members.filter((m) => !m.excluded).length,
									refText(item.ref, refIndex)
								)}
								<tr class="table-row">
									<td colspan="99" class="table-cell">
										<button
											type="button"
											class="btn btn-ghost btn-sm"
											aria-expanded={openDecoyGroups.has(key)}
											aria-label={text}
											onclick={() => toggleDecoyGroup(key)}
										>
											<Glyph name="chevron-right" class="chevron" />
											{text}
										</button>
									</td>
								</tr>
								{#if openDecoyGroups.has(key)}
									{#each item.members as member (member.index)}
										{@render trackRow(member)}
									{/each}
								{/if}
							{:else}
								{@render trackRow(item)}
							{/if}
						{/each}
					</tbody>
				</table>
			</div>
			{#if plan}
				<p class="review-tracks-table-muted" data-testid="rip-plan-line">{ripPlanLine(plan)}</p>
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
	.review-tracks-table-scroll {
		border: 1px solid var(--color-border);
		border-radius: var(--radius-md);
	}
	/* cell padding is 0.75rem/0.375rem (0.5rem horizontally for the Episode column), between
	   table's own default padding and table-compact's - a custom override
	   rather than either preset */
	.review-tracks-table {
		font-size: 0.75rem;
		line-height: 1rem;
	}
	.review-tracks-table .table-header,
	.review-tracks-table .table-cell {
		padding: 0.375rem 0.75rem;
	}
	.table-row[data-disabled='true'] {
		opacity: 0.4;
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
	.review-tracks-table-search-btn[aria-pressed='true'] {
		color: var(--color-primary);
	}
	.review-tracks-table-heading {
		font-size: 0.875rem;
		line-height: 1.25rem;
		font-weight: 600;
		color: var(--color-text-secondary);
	}
	.review-tracks-table-title {
		font-weight: 500;
		color: var(--color-text-secondary);
	}
	.review-tracks-table-faint {
		color: var(--color-text-faint);
	}
	.review-tracks-table-secondary {
		color: var(--color-text-secondary);
	}
	.review-tracks-table-muted {
		color: var(--color-text-muted);
	}
	.review-tracks-table-empty {
		font-size: 0.875rem;
		line-height: 1.25rem;
		color: var(--color-text-faint);
	}
</style>
