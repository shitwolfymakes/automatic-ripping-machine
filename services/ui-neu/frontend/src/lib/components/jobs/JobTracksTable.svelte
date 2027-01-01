<script lang="ts">
	import Alert from '$lib/components/shared/Alert.svelte';
	// A job's titles on its Disc tab, laid out as the review card lays them out: a film's in the feature,
	// extras and not-content groups, a series' in one table with the episode column, a CD's or data disc's
	// in one flat table, and a video disc not yet read into titles as its scanned titles. The rows are full
	// job rows: before the rip starts they are a review, after it they carry rip and transcode status, and
	// the other versions of a title list under its version chooser. A row with work under way or a failure
	// is listed even inside a closed fold. Every table stacks on a narrow screen.
	import type { Snippet } from 'svelte';
	import JobTrackRow from '$lib/components/jobs/JobTrackRow.svelte';
	import { canNameVersion } from '$lib/jobs/edition';
	import {
		manualEdits,
		playlistOf,
		refIndexOf,
		ripCountsLine,
		summaryLine,
		titleClassLabel
	} from '$lib/jobs/title-class';
	import { groupTitles, ripCounts, titleSummary, type RowNote } from '$lib/jobs/title-groups';
	import { factChips, trackToRow } from '$lib/jobs/review-rows';
	import ConfirmDialog from '$lib/components/shared/ConfirmDialog.svelte';
	import { tickHeading } from '$lib/jobs/rip-mode';
	import RipModeBadge from './RipModeBadge.svelte';
	import TitleGroupTable from './TitleGroupTable.svelte';
	import SeriesTitlesTable from './SeriesTitlesTable.svelte';
	import ReviewTracksTable from './ReviewTracksTable.svelte';
	import TitleTables from './TitleTables.svelte';
	import TitlesPendingNote from './TitlesPendingNote.svelte';
	import { isAdmin } from '$lib/stores/auth';
	import { cancelTrackRip } from '$lib/api/jobs';
	import { addToast } from '$lib/stores/toast.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import type { JobView, NamingPreviewItem, ScanTitle, TrackView } from '$lib/types/api.gen';
	import type { MusicTrackRow } from '$lib/music/tracks';
	import type { ReviewGate } from '$lib/jobs/review-gate';
	import { isVideoDiscType } from '$lib/jobs/type';
	import { noSelectAll } from './FamilyHead.svelte';

	interface Props {
		job: JobView;
		/** Until the first title rips the rows are a review; after it they show rip and transcode status. */
		gate: ReviewGate;
		tracks: TrackView[];
		/** The titles the disc scan found, shown while a video disc has no tracks yet. */
		scanTitles?: ScanTitle[];
		/** MakeMKV is still reading its own title list. */
		titlesPending?: boolean;
		previewByTrack: ReadonlyMap<string, NamingPreviewItem>;
		onexcludedchange: (trackId: string, excluded: boolean) => void | Promise<void>;
		/** The last include toggle that failed, shown on its track's row. */
		excludeError?: { trackId: string; message: string } | null;
		/** No session is routed to the job yet, so no track has a file name. */
		unrouted?: boolean;
		ontitleapplied: () => void;
		musicTracks?: MusicTrackRow[];
		canEditSongs?: boolean;
		onsongsave?: (index: number, raw: string) => Promise<void>;
		onstageretried: () => void;
		/** A title's rip cancel was accepted. */
		onripcancelled?: () => void;
		/** A track field was saved from its row: reload the job. */
		ontrackedited: () => void | Promise<void>;
	}

	let {
		job,
		gate,
		tracks,
		scanTitles = [],
		titlesPending = false,
		previewByTrack,
		onexcludedchange,
		excludeError = null,
		unrouted = false,
		ontitleapplied,
		musicTracks = [],
		canEditSongs = false,
		onsongsave,
		onstageretried,
		onripcancelled,
		ontrackedited
	}: Props = $props();

	let refIndex = $derived(refIndexOf(tracks));
	let phase = $derived<'review' | 'live'>(gate.ripStarted ? 'live' : 'review');
	let live = $derived(phase === 'live');
	// Picking another title as the film, and resetting to the session's rule, end when the rip starts.
	let canChoose = $derived($isAdmin && !gate.ripStarted);

	let isCd = $derived(job.disc_type === 'cd');
	let isVideo = $derived(isVideoDiscType(job.disc_type));
	// As on the review card: a TV video disc's titles are a series, any other video disc's a film.
	let series = $derived(isVideo && job.media_type === 'tv');
	let layout = $derived.by(() => {
		if (tracks.length === 0) return isVideo || scanTitles.length > 0 ? 'scanned' : 'none';
		if (!isVideo) return 'flat';
		return series ? 'series' : 'film';
	});
	let groups = $derived(layout === 'film' ? groupTitles(tracks) : []);
	let summary = $derived.by(() => {
		if (layout !== 'film') return '';
		const counts = gate.ripStarted ? ripCountsLine(ripCounts(tracks)) : '';
		return [...summaryLine(titleSummary(groups), job), ...(counts ? [counts] : [])].join(' | ');
	});

	// The naming preview's routing ignores session applications, so a job
	// given a session by hand still reads unrouted there. Any application,
	// running, finished or parked, means a session is set for these tracks.
	const hasSessionApplication = $derived(job.transcode_progress != null || !!job.parked_applications?.length);

	let editingTrackId = $state<string | null>(null);

	// The title whose rip cancel waits on its confirm dialog, and the one in flight.
	let confirmingCancel = $state<TrackView | null>(null);
	let cancellingTrackId = $state<string | null>(null);

	async function handleCancelRip(track: TrackView) {
		confirmingCancel = null;
		cancellingTrackId = track.id;
		try {
			await cancelTrackRip(job.id, track.id);
			onripcancelled?.();
		} catch (e) {
			addToast({ tone: 'error', title: 'Cancel failed', body: errorMessage(e, 'Unknown error') });
		} finally {
			cancellingTrackId = null;
		}
	}

	function handleTrackTitleApply() {
		editingTrackId = null;
		ontitleapplied();
	}
</script>

<!-- The header cells over every table of titles; the select-all box sits in the Rip header. -->
{#snippet head(selectAll: Snippet)}
	<th class="table-header">#</th>
	<!-- A CD's songs are named in place; a flat table has no category to pick. -->
	<th class="table-header">{isCd ? 'Name' : 'Title'}</th>
	{#if layout === 'film'}
		<th class="table-header">Edition</th>
	{/if}
	{#if series}
		<th class="table-header">Episode</th>
	{/if}
	{#if layout !== 'flat'}
		<th class="table-header">Category</th>
	{/if}
	<th class="table-header">Filename</th>
	<th class="table-header">Length</th>
	<th class="table-header">Size</th>
	<th class="table-header"><span class="flex items-center gap-1.5">{@render selectAll()}{tickHeading(job)}</span></th>
	{#if live}
		<th class="table-header">Rip status</th>
		<th class="table-header">Transcode</th>
	{/if}
{/snippet}

<!-- Under a title's name: why it is kept, Choose another while the review is open, its playlist,
     whether MakeMKV can rip it, and whether its tick or category was set by hand. -->
{#snippet titleNote(track: TrackView, rowNote: RowNote | null)}
	{@const edits = rowNote ? rowNote.edits : manualEdits(track)}
	{@const choose = live ? null : (rowNote?.chooseAnother ?? null)}
	{#if rowNote?.reason || choose}
		<div class="review-tracks-table-muted" data-testid="track-reason">
			{rowNote?.reason ?? ''}
			{#if choose}
				<button type="button" class="btn btn-link" onclick={choose}>Choose another</button>
			{/if}
		</div>
	{/if}
	<div class="mono review-tracks-table-secondary" data-testid="track-playlist">{playlistOf(track)}</div>
	{#if track.unrippable || edits.length > 0}
		<div class="flex flex-wrap items-center gap-1 mt-0.5">
			{#if track.unrippable}
				<span class="review-tracks-table-muted" data-testid="track-cant-rip">Can't rip</span>
			{/if}
			{#if edits.length > 0}
				<span class="badge badge-sm badge-warning" data-testid="track-changed">Changed by you</span>
			{/if}
		</div>
	{/if}
{/snippet}

{#snippet jobRow(track: TrackView, rowNote: RowNote | null, noted: boolean)}
	{#snippet note()}
		{@render titleNote(track, rowNote)}
	{/snippet}
	<JobTrackRow
		{job}
		{track}
		classLabel={titleClassLabel(track, refIndex)}
		chips={factChips(trackToRow(track, refIndex))}
		nameable={canNameVersion(track, tracks)}
		preview={previewByTrack.get(track.id)}
		tracksAreSeries={series}
		{phase}
		note={noted ? note : undefined}
		categoryColumn={layout !== 'flat'}
		editionColumn={layout === 'film'}
		editing={editingTrackId === track.id}
		ontoggleedit={() => {
			editingTrackId = editingTrackId === track.id ? null : track.id;
		}}
		oncloseedit={() => {
			editingTrackId = null;
		}}
		{onexcludedchange}
		excludeError={excludeError?.trackId === track.id ? excludeError.message : null}
		ontitleapplied={handleTrackTitleApply}
		{musicTracks}
		{canEditSongs}
		{onsongsave}
		{onstageretried}
		oncancelrip={() => (confirmingCancel = track)}
		cancellingRip={cancellingTrackId === track.id}
		{ontrackedited}
	/>
{/snippet}

{#snippet keptRow(track: TrackView, rowNote: RowNote)}
	{@render jobRow(track, rowNote, true)}
{/snippet}

{#snippet memberRow(track: TrackView)}
	{@render jobRow(track, null, true)}
{/snippet}

<TitleTables>
	{#if unrouted && !hasSessionApplication && tracks.length > 0}
		<Alert tone="info" class="mb-3">No session is routed to this job yet, so its tracks have no file names.</Alert>
	{/if}
	<!-- A series draws the note itself, under its own save error. -->
	{#if titlesPending && tracks.length > 0 && layout !== 'series'}
		<TitlesPendingNote />
	{/if}
	{#if layout === 'film'}
		<p class="mb-2 review-tracks-table-muted" data-testid="title-summary"><RipModeBadge {job} /> {summary}</p>
		<div class="flex flex-col gap-4">
			{#each groups as group (group.key)}
				<TitleGroupTable
					{group}
					{job}
					{tracks}
					canEdit={$isAdmin}
					isTv={false}
					onrefresh={ontrackedited}
					canReset={canChoose}
					{canChoose}
					{head}
					row={keptRow}
					member={memberRow}
					versionRows={live}
					responsive
				/>
			{/each}
		</div>
	{:else if layout === 'series'}
		<SeriesTitlesTable
			{job}
			{tracks}
			canEdit={$isAdmin}
			onrefresh={ontrackedited}
			canReset={canChoose}
			{canChoose}
			{head}
			row={keptRow}
			member={memberRow}
			responsive
			{titlesPending}
		/>
	{:else if layout === 'flat'}
		<h4 class="mb-2 review-tracks-table-heading">Tracks ({tracks.length})</h4>
		<div class="overflow-x-auto review-tracks-table-scroll">
			<table class="table review-tracks-table responsive-table">
				<thead>
					<tr>{@render head(noSelectAll)}</tr>
				</thead>
				<tbody>
					{#each tracks as track (track.id)}
						{@render jobRow(track, null, false)}
					{/each}
				</tbody>
			</table>
		</div>
	{:else if layout === 'scanned'}
		<ReviewTracksTable
			{job}
			{tracks}
			{scanTitles}
			{isVideo}
			isTv={job.media_type === 'tv'}
			isMusic={isCd}
			{titlesPending}
			onrefresh={ontrackedited}
			framed={false}
		/>
	{:else}
		<!-- Only a CD or data disc gets here: a video disc with no tracks lists its scanned titles. -->
		<p class="review-tracks-table-empty">No tracks yet.</p>
	{/if}
</TitleTables>

{#if confirmingCancel}
	{@const target = confirmingCancel}
	<ConfirmDialog
		open
		title="Cancel title rip"
		message={`Cancel the rip of track ${target.index}? Its file is discarded; the rest of the disc still rips.`}
		confirmLabel="Cancel rip"
		variant="danger"
		onconfirm={() => handleCancelRip(target)}
		oncancel={() => (confirmingCancel = null)}
	/>
{/if}
