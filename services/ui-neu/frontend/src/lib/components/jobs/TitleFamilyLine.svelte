<script lang="ts">
	// One family of titles: a toggle naming the titles and why they are left out, and when open, the version
	// chooser or the left-out list (decoys and copies, each saying whose it is). `open` may be bound so a kept
	// row's "Choose another" can open its family. A caller passing `member` lists the decoys and copies in its
	// own rows instead, under its `head` cells; a member whose row shows work under way or a failure
	// (`needsAttention`) is listed there with the fold closed too.
	import type { Snippet } from 'svelte';
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import { patchJob } from '$lib/api/jobs';
	import { errorMessage as toErrorMessage } from '$lib/utils/errors';
	import { formatTrackDuration } from '$lib/utils/format';
	import { familyHeading, manualEdits, playlistOf, refIndexOf, titleClassLabel } from '$lib/jobs/title-class';
	import { familyAnchor, type TitleFamily } from '$lib/jobs/title-groups';
	import { needsAttention } from '$lib/jobs/track-attention';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import LoadMoreButton from '$lib/components/shared/LoadMoreButton.svelte';
	import VersionSetChoice from './VersionSetChoice.svelte';

	interface Props {
		family: TitleFamily;
		job: JobView;
		tracks: TrackView[];
		/** An admin may pick another title as the film; anyone else reads the list. */
		canEdit: boolean;
		onrefresh?: () => void;
		open?: boolean;
		/** A family under an extra keeps one of its titles rather than choosing the film. */
		inExtras?: boolean;
		/** Offers Use as the film / Keep this one; defaults to `canEdit`. */
		canChoose?: boolean;
		/** The header cells over the caller's member rows. */
		head?: Snippet;
		/** One caller row per decoy or copy, in place of the family's own list. */
		member?: Snippet<[TrackView]>;
		/** Also lists a versions family's titles as caller rows, under the version chooser. */
		versionRows?: boolean;
		/** Stacks the caller's rows into label/value cards on a narrow screen. */
		responsive?: boolean;
	}
	let {
		family,
		job,
		tracks,
		canEdit,
		onrefresh,
		open = $bindable(),
		inExtras = false,
		canChoose,
		head,
		member,
		versionRows = false,
		responsive = false
	}: Props = $props();

	const PAGE = 5;

	let heading = $derived(familyHeading(family));
	let refIndex = $derived(refIndexOf(tracks));
	// A hand-set tick or category on any title of the family: the group's reset undoes it, so the line says so.
	let changed = $derived(family.members.some((t) => manualEdits(t).length > 0));
	let showAll = $state(false);
	// The first page, and past it any member whose row must not be hidden.
	let shown = $derived(showAll ? family.members : family.members.filter((t, at) => at < PAGE || needsAttention(t)));
	let busy = $state(false);
	let error = $state<string | null>(null);
	let choose = $derived(canChoose ?? canEdit);
	let chooseLabel = $derived(inExtras ? 'Keep this one' : 'Use as the film');
	// Every version, ticked or not: a full-disc rip reads the unticked ones too, so each has a status to show.
	let versionMembers = $derived(family.kind === 'versions' && versionRows ? family.members : []);
	// Listed with the fold closed, so a running rip, its Cancel button and a failure are not hidden.
	let urgent = $derived(member ? family.members.filter(needsAttention) : []);

	async function keepTitle(track: TrackView) {
		busy = true;
		error = null;
		try {
			await patchJob(job.id, { tracks: [{ track_id: track.id, make_kept: true }] });
			onrefresh?.();
		} catch (e) {
			error = toErrorMessage(e, 'Unknown error');
		} finally {
			busy = false;
		}
	}
</script>

{#snippet callerTable(rows: TrackView[])}
	<div class="overflow-x-auto review-tracks-table-scroll">
		<table class="table review-tracks-table {responsive ? 'responsive-table' : ''}">
			{#if head}
				<thead><tr>{@render head()}</tr></thead>
			{/if}
			<tbody>
				{#each rows as track (track.id)}
					{@render member?.(track)}
					{#if family.kind === 'left-out' && choose && !track.unrippable}
						<tr>
							<td colspan="99" class="table-cell" data-label="">
								<button type="button" class="btn btn-sm" disabled={busy} onclick={() => keepTitle(track)}
									>{chooseLabel}</button
								>
							</td>
						</tr>
					{/if}
				{/each}
			</tbody>
		</table>
	</div>
{/snippet}

{#snippet showMore()}
	{#if shown.length < family.members.length}
		<div class="mt-2 flex items-center gap-2">
			<span class="review-tracks-table-muted">Showing {shown.length} of {family.members.length}</span>
			<LoadMoreButton loading={false} label="Show all {family.members.length}" onclick={() => (showAll = true)} />
		</div>
	{/if}
{/snippet}

<div class="panel-section" id={familyAnchor(family)} data-testid="title-family" data-kind={family.kind}>
	<div class="flex flex-wrap items-center gap-1.5">
		<button type="button" class="btn btn-ghost btn-sm" aria-expanded={!!open} onclick={() => (open = !open)}>
			<Glyph name="chevron-right" class="chevron" />
			<span class="review-tracks-table-title">{heading.title}</span>
		</button>
		<span class="review-tracks-table-muted">{heading.reason}</span>
		{#if changed}
			<span class="badge badge-sm badge-warning" data-testid="family-changed">Changed by you</span>
		{/if}
	</div>
	{#if open}
		<div class="mt-2">
			{#if error}
				<p class="field-error mb-2">{error}</p>
			{/if}
			{#if family.kind === 'versions' && family.set}
				<VersionSetChoice {job} set={family.set} {tracks} {canEdit} {onrefresh} />
				{#if member && versionMembers.length > 0}
					<div class="mt-2">{@render callerTable(versionMembers)}</div>
				{/if}
			{:else if member}
				{@render callerTable(shown)}
				{@render showMore()}
			{:else if family.kind === 'left-out'}
				<div class="overflow-x-auto review-tracks-table-scroll">
					<table class="table review-tracks-table">
						<thead>
							<tr>
								<th class="table-header">#</th>
								<th class="table-header">Playlist</th>
								<th class="table-header">Length</th>
								<th class="table-header">Left out as</th>
								<th class="table-header"></th>
							</tr>
						</thead>
						<tbody>
							{#each shown as track (track.id)}
								<tr class="table-row">
									<td class="table-cell mono">{track.index}</td>
									<td class="table-cell mono review-tracks-table-secondary">{playlistOf(track)}</td>
									<td class="table-cell review-tracks-table-secondary">
										{formatTrackDuration(track.duration_seconds ?? track.expected_duration_seconds)}
									</td>
									<td class="table-cell review-tracks-table-secondary">
										{titleClassLabel(track, refIndex)?.text ?? ''}
									</td>
									<td class="table-cell">
										{#if track.unrippable}
											<span class="review-tracks-table-muted">Can't rip</span>
										{:else if choose}
											<button type="button" class="btn btn-sm" disabled={busy} onclick={() => keepTitle(track)}
												>{chooseLabel}</button
											>
										{/if}
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
				{@render showMore()}
			{/if}
		</div>
	{:else if urgent.length > 0}
		<div class="mt-2">{@render callerTable(urgent)}</div>
	{/if}
</div>
