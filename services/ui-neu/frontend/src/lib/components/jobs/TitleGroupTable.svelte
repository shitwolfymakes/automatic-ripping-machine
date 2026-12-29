<script lang="ts">
	// One group of the review card's titles: its heading, the kept rows in a seven-column table, and a
	// fold-out per family of titles hanging off a kept row. Not content folds up under its own heading.
	// A caller passing `head` and `row` draws the rows itself: `head` gets the group's select-all box for
	// its Rip header, `row` gets each kept title with what the table knows about it.
	import { tick, type Snippet } from 'svelte';
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import { patchJob, updateTrack } from '$lib/api/jobs';
	import { errorMessage as toErrorMessage } from '$lib/utils/errors';
	import { formatTrackDuration } from '$lib/utils/format';
	import { trackSizeLabel } from '$lib/jobs/track-fields';
	import { categoryText } from '$lib/jobs/review-rows';
	import { canTick, tickMeaning, tickTitle, type TickEdit } from '$lib/jobs/rip-plan';
	import { groupCountText, tickHeading } from '$lib/jobs/rip-mode';
	import SelectAllBox from '../shared/SelectAllBox.svelte';
	import {
		NOT_LISTED_LABEL,
		keptReasonText,
		manualEdits,
		notContentText,
		playlistOf,
		refIndexOf
	} from '$lib/jobs/title-class';
	import {
		familyAnchor,
		leftOutOf,
		type GroupKey,
		type RowNote,
		type TitleFamily,
		type TitleGroup
	} from '$lib/jobs/title-groups';
	import { plainRowNote } from '$lib/jobs/title-row-note';
	import FamilyHead from './FamilyHead.svelte';
	import TitleFamilyLine from './TitleFamilyLine.svelte';
	import TrackCategorySelect from './TrackCategorySelect.svelte';
	import TrackTitleSearch from '../match/TrackTitleSearch.svelte';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import EditionField from './EditionField.svelte';
	import { canNameVersion, editionEdited, editionLocked } from '$lib/jobs/edition';
	import { whenCutOff } from '$lib/ui/when-cut-off';

	interface Props {
		group: TitleGroup;
		job: JobView;
		/** Every title of the job: a class label names the row a title points at. */
		tracks: TrackView[];
		/** An admin may tick titles and pick categories; anyone else reads them. */
		canEdit: boolean;
		isTv: boolean;
		onrefresh?: () => void;
		/** Shows Reset to the session's rule; defaults to `canEdit`. */
		canReset?: boolean;
		/** Offers Use as the film / Keep this one in the families; defaults to `canEdit`. */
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
	}
	let {
		group,
		job,
		tracks,
		canEdit,
		isTv,
		onrefresh,
		canReset,
		canChoose,
		head,
		row,
		member,
		versionRows = false,
		responsive = false
	}: Props = $props();

	const GROUP_NAME: Record<GroupKey, string> = {
		feature: 'Feature',
		extras: 'Extras',
		'not-content': 'Not content'
	};

	let name = $derived(GROUP_NAME[group.key]);
	let refIndex = $derived(refIndexOf(tracks));
	let notContent = $derived(group.key === 'not-content');

	let error = $state<string | null>(null);
	let busy = $state(false);
	let openSearchIds = $state<Set<string>>(new Set());
	/** Which family fold-outs are open, by their anchor. */
	let openFamilies = $state<Record<string, boolean>>({});
	let notContentOpen = $state(false);
	let showTable = $derived(!notContent || notContentOpen);

	// The select-all covers the kept rows that can rip; family members have their own choices.
	let tickable = $derived(canEdit && !notContent ? group.kept.filter((t) => canTick(t, job)) : []);
	let showReset = $derived(canReset ?? canEdit);
	// The card's own seven-column grid; a caller's columns size themselves.
	let cardGrid = $derived(!head && !row);

	// Hand-set ticks and categories anywhere in the group, family members included: the reset undoes them all.
	let edited = $derived(
		[...group.kept, ...group.families.flatMap((f) => f.members)]
			.map((t) => ({ track_id: t.id, revert_fields: manualEdits(t) }))
			.filter((e) => e.revert_fields.length > 0)
	);

	async function resetToRule() {
		busy = true;
		error = null;
		try {
			await patchJob(job.id, { tracks: edited });
			onrefresh?.();
		} catch (e) {
			error = `Failed to reset the titles: ${toErrorMessage(e, 'Unknown error')}`;
		} finally {
			busy = false;
		}
	}

	function skippedOf(track: TrackView): TitleFamily | undefined {
		return leftOutOf(group, track);
	}

	function keptReason(track: TrackView): string | null {
		const decoys =
			skippedOf(track)?.members.filter((t) => t.title_class === 'decoy' && t.title_class_ref === track.source_ref)
				.length ?? 0;
		return keptReasonText(track, 1 + decoys);
	}

	/** The title's name: its own title, the playlist's name, else the job's title, with the year after a title. */
	function nameOf(track: TrackView): string {
		if (notContent) return notContentText(track, refIndex).title;
		if (track.title) return track.year ? `${track.title} (${track.year})` : track.title;
		if (track.playlist_name) return track.playlist_name;
		const title = job.title || 'Untitled';
		return job.year ? `${title} (${job.year})` : title;
	}

	async function setExcluded(track: TrackView, excluded: boolean) {
		error = null;
		try {
			await updateTrack(job.id, track.id, { excluded });
			onrefresh?.();
		} catch (e) {
			error = `Failed to update track: ${toErrorMessage(e, 'Unknown error')}`;
		}
	}

	async function setTicks(edits: TickEdit[]): Promise<boolean> {
		busy = true;
		error = null;
		try {
			await patchJob(job.id, { tracks: edits });
			onrefresh?.();
			return true;
		} catch (e) {
			error = `Failed to update the titles: ${toErrorMessage(e, 'Unknown error')}`;
			return false;
		} finally {
			busy = false;
		}
	}

	function toggleSearch(trackId: string) {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- copy-on-write; reassigning the $state variable triggers updates
		const next = new Set(openSearchIds);
		if (next.has(trackId)) next.delete(trackId);
		else next.add(trackId);
		openSearchIds = next;
	}

	function handleTitleApply(trackId: string) {
		openSearchIds = new Set([...openSearchIds].filter((id) => id !== trackId));
		onrefresh?.();
	}

	async function chooseAnother(family: TitleFamily) {
		const anchor = familyAnchor(family);
		openFamilies[anchor] = true;
		await tick();
		document.getElementById(anchor)?.scrollIntoView({ block: 'nearest' });
	}

	function noteOf(track: TrackView): RowNote {
		const skipped = notContent ? undefined : skippedOf(track);
		const note = plainRowNote(track, refIndex);
		return {
			...note,
			reason: notContent ? notContentText(track, refIndex).detail : keptReason(track),
			chooseAnother: skipped ? () => chooseAnother(skipped) : null,
			facts: note.facts.filter((c) => c.testid !== 'track-unrippable')
		};
	}
</script>

{#snippet selectAllBox()}
	<SelectAllBox tracks={tickable} label="{tickHeading(job)} every title in {name}" disabled={busy} onset={setTicks} />
{/snippet}

{#snippet familyHead()}
	{#if head}<FamilyHead {head} />{/if}
{/snippet}

{#snippet cardRow(track: TrackView)}
	{@const ticked = !track.excluded}
	{@const { reason, chooseAnother: openFamily, label, facts, edits } = noteOf(track)}
	{@const skipped = notContent ? undefined : skippedOf(track)}
	{@const category = categoryText({ category: track.category ?? null, versionName: null }, false)}
	<tr class="table-row">
		<td class="table-cell mono">{track.index}</td>
		<td class="table-cell has-tooltip" use:whenCutOff={nameOf(track)}>
			<div class="flex items-center gap-1.5">
				<span class="truncate title-group-title review-tracks-table-title">{nameOf(track)}</span>
				{#if !notContent}
					<button
						type="button"
						onclick={() => toggleSearch(track.id)}
						class="btn btn-icon review-tracks-table-search-btn"
						aria-pressed={openSearchIds.has(track.id)}
						title={openSearchIds.has(track.id) ? 'Close search' : 'Search title'}
					>
						<svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
							<circle cx="11" cy="11" r="8" /><path d="m21 21-4.35-4.35" />
						</svg>
					</button>
				{/if}
			</div>
			{#if reason}
				<div class="review-tracks-table-muted" data-testid="track-reason">
					{reason}
					{#if skipped}
						<a
							class="btn-link"
							href="#{familyAnchor(skipped)}"
							onclick={(e) => {
								e.preventDefault();
								openFamily?.();
							}}>Choose another</a
						>
					{/if}
				</div>
			{/if}
			{#if label || facts.length > 0 || edits.length > 0}
				<div class="flex flex-wrap items-center gap-1 mt-0.5">
					{#if edits.length > 0}
						<span class="badge badge-sm badge-warning" data-testid="track-changed">Changed by you</span>
					{/if}
					{#if label}
						<span class="badge badge-sm {label.tone === 'info' ? 'badge-info' : ''}" data-testid="track-class-label"
							>{label.text}</span
						>
					{/if}
					{#each facts as chip (chip.testid)}
						<span class="badge badge-sm badge-info" data-testid={chip.testid}>{chip.text}</span>
					{/each}
				</div>
			{/if}
		</td>
		<td class="table-cell">
			{#if track.edition || canNameVersion(track, tracks)}
				<EditionField
					jobId={job.id}
					trackId={track.id}
					edition={track.edition}
					edited={editionEdited(track)}
					{canEdit}
					locked={editionLocked(job)}
					onsaved={onrefresh}
				/>
			{/if}
		</td>
		<td class="table-cell">
			{#if ticked && !track.unrippable}
				{#if canEdit}
					<TrackCategorySelect jobId={job.id} {track} {isTv} onsaved={onrefresh} />
				{:else if category}
					<span class="review-tracks-table-secondary">{category}</span>
				{/if}
			{/if}
		</td>
		<td class="table-cell review-tracks-table-secondary">
			{formatTrackDuration(track.duration_seconds ?? track.expected_duration_seconds)}
		</td>
		<td class="table-cell mono review-tracks-table-secondary">{trackSizeLabel(track)}</td>
		<td class="table-cell">
			{#if track.unrippable}
				<span class="review-tracks-table-muted">Can't rip</span>
			{:else if canEdit}
				{@const meaning = tickMeaning(track, job)}
				<input
					type="checkbox"
					aria-label="Include track {track.index}"
					checked={ticked}
					onchange={(e) => setExcluded(track, !e.currentTarget.checked)}
					title={tickTitle(meaning)}
					disabled={busy || meaning === 'not-ripped'}
				/>
			{:else}
				<span class="review-tracks-table-faint">{ticked ? 'Included' : 'Excluded'}</span>
			{/if}
		</td>
		<td class="table-cell mono">
			<div class="review-tracks-table-secondary">{playlistOf(track)}</div>
			{#if track.unrippable}
				<div class="review-tracks-table-muted">{NOT_LISTED_LABEL}</div>
			{/if}
		</td>
	</tr>
	{#if openSearchIds.has(track.id)}
		<tr>
			<td colspan="8" class="px-3 py-2">
				<TrackTitleSearch
					jobId={job.id}
					{track}
					mediaType={job.media_type}
					onapply={() => handleTitleApply(track.id)}
					onclear={() => onrefresh?.()}
					onclose={() => toggleSearch(track.id)}
				/>
			</td>
		</tr>
	{/if}
{/snippet}

{#if group.total > 0}
	<section data-testid="title-group-{group.key}">
		<h4 class="mb-2 review-tracks-table-heading">
			{#if notContent}
				<button
					type="button"
					class="btn btn-ghost btn-sm"
					aria-expanded={notContentOpen}
					onclick={() => (notContentOpen = !notContentOpen)}
				>
					<Glyph name="chevron-right" class="chevron" />
					{name}
				</button>
			{:else}
				{name}
			{/if}
			<span class="review-tracks-table-muted">{groupCountText(group, job)}</span>
			{#if showReset && edited.length > 0}
				<button type="button" class="btn btn-link" disabled={busy} onclick={resetToRule}
					>Reset to the session's rule</button
				>
			{/if}
		</h4>
		{#if error}
			<p class="field-error mb-2">{error}</p>
		{/if}
		{#if showTable}
			<div class="overflow-x-auto review-tracks-table-scroll">
				<table
					class="table review-tracks-table {cardGrid ? 'title-group-table' : ''} {responsive ? 'responsive-table' : ''}"
				>
					{#if cardGrid}
						<colgroup>
							<!-- #, Title, Edition, Category, Length, Size, Rip, Source: one grid for every group. -->
							<col class="title-group-col-num" />
							<col />
							<col class="title-group-col-edition" />
							<col class="title-group-col-category" />
							<col class="title-group-col-length" />
							<col class="title-group-col-size" />
							<col class="title-group-col-rip" />
							<col class="title-group-col-source" />
						</colgroup>
					{/if}
					<thead>
						<tr>
							{#if head}
								{@render head(selectAllBox)}
							{:else}
								<th class="table-header">#</th>
								<th class="table-header">Title</th>
								<th class="table-header">Edition</th>
								<th class="table-header">Category</th>
								<th class="table-header">Length</th>
								<th class="table-header">Size</th>
								<th class="table-header">
									{#if tickable.length > 0}
										<span class="flex items-center gap-1.5">
											{@render selectAllBox()}
											{tickHeading(job)}
										</span>
									{:else}
										{tickHeading(job)}
									{/if}
								</th>
								<th class="table-header">Source</th>
							{/if}
						</tr>
					</thead>
					<tbody>
						{#each group.kept as track (track.id)}
							{#if row}
								{@render row(track, noteOf(track))}
							{:else}
								{@render cardRow(track)}
							{/if}
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
		{#each group.families as family (familyAnchor(family))}
			<div class="mt-2">
				<TitleFamilyLine
					{family}
					{job}
					{tracks}
					{canEdit}
					{onrefresh}
					inExtras={group.key === 'extras'}
					{canChoose}
					head={head ? familyHead : undefined}
					{member}
					{versionRows}
					{responsive}
					bind:open={openFamilies[familyAnchor(family)]}
				/>
			</div>
		{/each}
	</section>
{/if}

<style>
	.title-group-table {
		table-layout: fixed;
		width: 100%;
	}
	.title-group-col-num {
		width: 5%;
	}
	.title-group-col-edition {
		width: 18%;
	}
	.title-group-col-category {
		width: 13%;
	}
	.title-group-col-length {
		width: 9%;
	}
	.title-group-col-size {
		width: 9%;
	}
	.title-group-col-rip {
		/* Fits the select-all box and "Transcode" at any table width; Title takes what is left. */
		width: 8.5rem;
	}
	.title-group-col-source {
		width: 14%;
	}
	/* The title shrinks to its cell and is cut off there (a block box, so it can be), the look-up
	   button kept beside it. */
	.title-group-title {
		display: block;
		min-width: 0;
	}
</style>
