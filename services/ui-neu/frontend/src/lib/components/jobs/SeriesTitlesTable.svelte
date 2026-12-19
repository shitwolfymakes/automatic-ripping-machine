<script lang="ts">
	// A series' titles in one table: its kept titles in episode order, those with no episode last, the families
	// hanging off each under its row, and not content in a group of its own below. A caller passing
	// `head` and `row` draws the rows itself, and `member` the family rows.
	import type { Snippet } from 'svelte';
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import { patchJob, updateTrack } from '$lib/api/jobs';
	import { errorMessage as toErrorMessage } from '$lib/utils/errors';
	import { formatTrackDuration } from '$lib/utils/format';
	import { trackToRow, nonEpisode, factChips } from '$lib/jobs/review-rows';
	import { refIndexOf, NOT_LISTED_LABEL } from '$lib/jobs/title-class';
	import { plainRowNote } from '$lib/jobs/title-row-note';
	import FamilyHead from './FamilyHead.svelte';
	import { familiesOf, familyAnchor, groupTitles, type RowNote } from '$lib/jobs/title-groups';
	import { canTick, tickMeaning, tickTitle, type TickEdit } from '$lib/jobs/rip-plan';
	import { inEpisodeOrder } from '$lib/episodes/episode-order';
	import { extraRoleLabel } from '$lib/jobs/track-roles';
	import SelectAllBox from '../shared/SelectAllBox.svelte';
	import TrackTitleSearch from '../match/TrackTitleSearch.svelte';
	import TrackCategorySelect from './TrackCategorySelect.svelte';
	import { tickHeading } from '$lib/jobs/rip-mode';
	import RipModeBadge from './RipModeBadge.svelte';
	import TitleGroupTable from './TitleGroupTable.svelte';
	import TitleFamilyLine from './TitleFamilyLine.svelte';
	import EpisodeNumberField from './EpisodeNumberField.svelte';
	import TitlesPendingNote from './TitlesPendingNote.svelte';

	interface Props {
		job: JobView;
		tracks: TrackView[];
		/** An admin may tick titles, pick categories and number episodes; anyone else reads them. */
		canEdit: boolean;
		onrefresh?: () => void;
		/** The generated file name per track id, when a session names them: shown as the episode. */
		fileNames?: Map<string, string>;
		/** Shows Not content's Reset to the session's rule; defaults to `canEdit`. */
		canReset?: boolean;
		/** Offers Keep this one / Use as the film in the families; defaults to `canEdit`. */
		canChoose?: boolean;
		/** The caller's header cells; its argument is the select-all box. */
		head?: Snippet<[Snippet]>;
		/** The caller's row for a kept title, in place of the card row. */
		row?: Snippet<[TrackView, RowNote]>;
		/** The caller's row for a family member, in place of the family's own list. */
		member?: Snippet<[TrackView]>;
		/** Also lists the ticked other versions of a title as `member` rows. */
		versionRows?: boolean;
		/** Stacks the caller's rows into label/value cards on a narrow screen. */
		responsive?: boolean;
		/** MakeMKV is still reading its own title list: the note sits under any save error. */
		titlesPending?: boolean;
	}
	let {
		job,
		tracks,
		canEdit,
		onrefresh,
		fileNames = new Map(),
		canReset,
		canChoose,
		head,
		row,
		member,
		versionRows = false,
		responsive = false,
		titlesPending = false
	}: Props = $props();

	let refIndex = $derived(refIndexOf(tracks));
	let groups = $derived(groupTitles(tracks));
	let notContent = $derived(groups.find((g) => g.key === 'not-content' && g.kept.length > 0));
	// A family under an episode or extra keeps one of its titles; only one under the film chooses the film.
	// The kept rows of the extras group: their families keep a title rather than choosing the film.
	let extras = $derived(new Set(groups.find((g) => g.key === 'extras')?.kept.map((t) => t.id) ?? []));
	let kept = $derived(
		inEpisodeOrder(
			groups
				.filter((g) => g.key !== 'not-content')
				.flatMap((g) => g.kept)
				.sort((a, b) => a.index - b.index),
			(t) => ({
				season: t.season ?? job.season ?? null,
				episode: extraRoleLabel(t.role) ? null : (t.episode_number ?? null)
			})
		)
	);
	// The select-all covers the kept rows that can rip; family members have their own choices.
	let tickable = $derived(canEdit ? kept.filter((t) => canTick(t, job)) : []);

	let openSearchTrackIds = $state<Set<string>>(new Set());
	let errorMessage = $state<string | null>(null);

	async function handleTrackFieldUpdate(
		trackId: string,
		field: 'episode_number' | 'excluded',
		value: number | boolean | null
	) {
		errorMessage = null;
		try {
			await updateTrack(job.id, trackId, { [field]: value });
			onrefresh?.();
		} catch (e) {
			errorMessage = `Failed to update track: ${toErrorMessage(e, 'Unknown error')}`;
		}
	}

	async function setTicks(edits: TickEdit[]): Promise<boolean> {
		errorMessage = null;
		try {
			await patchJob(job.id, { tracks: edits });
			onrefresh?.();
			return true;
		} catch (e) {
			errorMessage = `Failed to update the titles: ${toErrorMessage(e, 'Unknown error')}`;
			return false;
		}
	}

	function toggleTrackSearch(trackId: string) {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- copy-on-write; reassigning the $state variable triggers updates
		const next = new Set(openSearchTrackIds);
		if (next.has(trackId)) next.delete(trackId);
		else next.add(trackId);
		openSearchTrackIds = next;
	}

	function handleTrackTitleApply(trackId: string) {
		openSearchTrackIds = new Set([...openSearchTrackIds].filter((id) => id !== trackId));
		onrefresh?.();
	}
</script>

<!-- No select-all over a series' episodes. -->
{#snippet familyHead()}
	{#if head}<FamilyHead {head} />{/if}
{/snippet}

{#snippet cardRow(track: TrackView)}
	{@const r = trackToRow(track, refIndex)}
	{@const trackId = track.id}
	<tr class="table-row">
		<td class="table-cell mono">{r.index}</td>
		<td class="table-cell review-tracks-table-clickable" onclick={() => toggleTrackSearch(trackId)}>
			{#if r.title}
				<div class="flex items-center gap-1.5">
					<span class="review-tracks-table-title">{r.title}</span>
					{#if r.year}
						<span class="review-tracks-table-faint">({r.year})</span>
					{/if}
				</div>
			{:else}
				<span class="review-tracks-table-faint"
					>{job.title || 'Untitled'}{#if job.year}
						({job.year}){/if}</span
				>
			{/if}
			<div class="flex flex-wrap items-center gap-1 mt-0.5">
				{#each factChips(r) as chip (chip.testid)}
					<span class="chip chip-sm chip-{chip.tone}" data-testid={chip.testid}>{chip.text}</span>
				{/each}
			</div>
			{#if canEdit}
				<div class="mt-1">
					<TrackCategorySelect jobId={job.id} {track} isTv onsaved={onrefresh} />
				</div>
			{/if}
		</td>
		<td class="table-cell">
			{#if fileNames.get(trackId)}
				<!-- A session names the track: the generated name is the episode. -->
				<span class="mono review-tracks-table-generated" data-testid="track-generated-name"
					>{fileNames.get(trackId)}</span
				>
			{:else if nonEpisode(r)}
				<span class="chip chip-sm" data-testid="track-role">{nonEpisode(r)}</span>
			{:else}
				<EpisodeNumberField
					number={r.episodeNumber}
					name={r.episodeName}
					label="Episode number of track {r.index}"
					disabled={r.excluded}
					onchange={(episode) => handleTrackFieldUpdate(trackId, 'episode_number', episode)}
				/>
			{/if}
		</td>
		<td class="table-cell review-tracks-table-secondary">{formatTrackDuration(r.durationSeconds)}</td>
		<td class="table-cell mono review-tracks-table-secondary">{r.sizeLabel}</td>
		<td class="table-cell">
			{#if canEdit}
				{@const meaning = tickMeaning(track, job)}
				<input
					type="checkbox"
					aria-label="Include track {r.index}"
					checked={!r.excluded}
					onchange={(e) => handleTrackFieldUpdate(trackId, 'excluded', !e.currentTarget.checked)}
					title={r.unrippable ? NOT_LISTED_LABEL : tickTitle(meaning)}
					disabled={meaning === 'not-ripped' || r.unrippable}
				/>
			{:else}
				<span class="review-tracks-table-faint">{r.excluded ? 'Excluded' : 'Included'}</span>
			{/if}
		</td>
		<td class="table-cell mono review-tracks-table-muted">
			{r.sourceName}
			{#if r.classLabel}
				<div>
					<span class="chip chip-sm {r.classLabel.tone === 'info' ? 'chip-info' : ''}" data-testid="track-class-label"
						>{r.classLabel.text}</span
					>
				</div>
			{/if}
		</td>
		<td class="table-cell">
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
		</td>
	</tr>
	{#if openSearchTrackIds.has(trackId)}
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

{#snippet selectAllBox()}
	<SelectAllBox tracks={tickable} label="{tickHeading(job, 'Include')} every title" onset={setTicks} />
{/snippet}

<div>
	{#if errorMessage}
		<p class="field-error mb-2">{errorMessage}</p>
	{/if}
	{#if titlesPending}
		<TitlesPendingNote />
	{/if}
	<h4 class="mb-2 review-tracks-table-heading">Tracks ({kept.length}) <RipModeBadge {job} /></h4>
	<div class="overflow-x-auto review-tracks-table-scroll">
		<table class="table review-tracks-table {responsive ? 'responsive-table' : ''}">
			<thead>
				<tr>
					{#if head}
						{@render head(selectAllBox)}
					{:else}
						<th class="table-header">#</th>
						<th class="table-header">Title</th>
						<th class="table-header">Episode</th>
						<th class="table-header">Length</th>
						<th class="table-header">Size</th>
						<th class="table-header"
							><span class="flex items-center gap-1.5">{@render selectAllBox()}{tickHeading(job, 'Include')}</span></th
						>
						<th class="table-header">Source</th>
						<th class="table-header w-8"></th>
					{/if}
				</tr>
			</thead>
			<tbody>
				{#each kept as track (track.id)}
					{#if row}
						{@render row(track, plainRowNote(track, refIndex))}
					{:else}
						{@render cardRow(track)}
					{/if}
					{#each familiesOf(groups, track) as family (familyAnchor(family))}
						<tr>
							<td colspan="99" class="table-cell" data-label=""
								><TitleFamilyLine
									{family}
									{job}
									{tracks}
									{canEdit}
									{onrefresh}
									inExtras={extras.has(track.id)}
									{canChoose}
									head={head ? familyHead : undefined}
									{member}
									{versionRows}
									{responsive}
								/></td
							>
						</tr>
					{/each}
				{/each}
			</tbody>
		</table>
	</div>
	{#if notContent}
		<div class="mt-4">
			<TitleGroupTable
				group={notContent}
				{job}
				{tracks}
				{canEdit}
				isTv
				{onrefresh}
				{canReset}
				{canChoose}
				{head}
				{row}
				{member}
				{versionRows}
				{responsive}
			/>
		</div>
	{/if}
</div>

<style>
	.review-tracks-table-clickable {
		cursor: pointer;
	}
	.review-tracks-table-clickable:hover {
		background: var(--color-primary-tint-1);
	}
	.review-tracks-table-generated {
		font-size: 0.8125rem;
		color: var(--color-text);
	}
</style>
