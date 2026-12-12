<script lang="ts">
	import JobTrackRow from '$lib/components/jobs/JobTrackRow.svelte';
	import { canNameVersion } from '$lib/jobs/edition';
	import { refIndexOf, titleClassLabel } from '$lib/jobs/title-class';
	import { factChips, trackToRow } from '$lib/jobs/review-rows';
	import ConfirmDialog from '$lib/components/shared/ConfirmDialog.svelte';
	import { cancelTrackRip } from '$lib/api/jobs';
	import { addToast } from '$lib/stores/toast.svelte';
	import { errorMessage } from '$lib/utils/errors';
	import type { JobView, NamingPreviewItem, TrackView } from '$lib/types/api.gen';
	import type { MusicTrackRow } from '$lib/music/tracks';
	import type { ReviewGate } from '$lib/jobs/review-gate';

	interface Props {
		job: JobView;
		/** Until the first title rips the rows are a review; after it they show rip and transcode status. */
		gate: ReviewGate;
		tracks: TrackView[];
		tracksAreSeries: boolean;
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
		ontrackedited: () => void;
	}

	let {
		job,
		gate,
		tracks,
		tracksAreSeries,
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

<section>
	<div class="mb-3 flex items-center justify-between">
		<h2 class="job-detail-section-title">
			Tracks ({tracks.length})
		</h2>
	</div>
	{#if unrouted && !hasSessionApplication}
		<p class="alert alert-info mb-3">No session is routed to this job yet, so its tracks have no file names.</p>
	{/if}
	<div class="overflow-x-auto job-detail-table-scroll">
		<table class="table responsive-table">
			<thead>
				<tr>
					<th class="table-header">#</th>
					<th class="table-header">Title</th>
					<th class="table-header">Category</th>
					{#if tracksAreSeries}
						<th class="table-header">Episode</th>
					{/if}
					<th class="table-header">Filename</th>
					<th class="table-header">Length</th>
					<th class="table-header">Size</th>
					<th class="table-header">Rip</th>
					{#if phase === 'live'}
						<th class="table-header">Rip status</th>
						<th class="table-header">Transcode</th>
					{/if}
				</tr>
			</thead>
			<tbody>
				{#each tracks as track (track.id)}
					{@const preview = previewByTrack.get(track.id)}
					<JobTrackRow
						{job}
						{track}
						classLabel={titleClassLabel(track, refIndex)}
						chips={factChips(trackToRow(track, refIndex))}
						nameable={canNameVersion(track, tracks)}
						{preview}
						{tracksAreSeries}
						{phase}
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
				{/each}
			</tbody>
		</table>
	</div>
</section>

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

<style>
	.job-detail-section-title {
		font-size: 1.125rem;
		line-height: 1.75rem;
		font-weight: 600;
		color: var(--color-text);
	}
	.job-detail-table-scroll {
		border: 1px solid var(--color-border);
		border-radius: var(--radius-lg);
	}
</style>
