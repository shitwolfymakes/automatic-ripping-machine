<script lang="ts">
	import { canNameVersion } from '$lib/jobs/edition';
	import JobTrackRow from '$lib/components/jobs/JobTrackRow.svelte';
	import { trackToRow, rowChips } from '$lib/jobs/review-rows';
	import { refIndexOf, titleClassLabel } from '$lib/jobs/title-class';
	import type { JobView, NamingPreviewItem, TrackView } from '$lib/types/api.gen';
	import type { MusicTrackRow } from '$lib/music/tracks';

	interface Props {
		job: JobView;
		tracks: TrackView[];
		tracksAreSeries: boolean;
		previewByTrack: ReadonlyMap<string, NamingPreviewItem>;
		onexcludedchange: (trackId: string, excluded: boolean) => void | Promise<void>;
		/** The last include toggle that failed, shown on its track's row. */
		excludeError?: { trackId: string; message: string } | null;
		ontitleapplied: () => void;
		onstageretried: () => void;
		musicTracks?: MusicTrackRow[];
		canEditSongs?: boolean;
		onsongsave?: (index: number, raw: string) => Promise<void>;
	}

	let {
		job,
		tracks,
		tracksAreSeries,
		previewByTrack,
		onexcludedchange,
		excludeError = null,
		ontitleapplied,
		onstageretried,
		musicTracks = [],
		canEditSongs = false,
		onsongsave
	}: Props = $props();

	let refIndex = $derived(refIndexOf(tracks));

	let editingTrackId = $state<string | null>(null);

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
	<div class="overflow-x-auto job-detail-table-scroll">
		<table class="table responsive-table">
			<thead>
				<tr>
					<th class="table-header">#</th>
					<th class="table-header">Kind</th>
					<th class="table-header">Title</th>
					{#if tracksAreSeries}
						<th class="table-header">Episode</th>
					{/if}
					<th class="table-header">Filename</th>
					<th class="table-header">Length</th>
					<th class="table-header">Size</th>
					<th class="table-header">Include</th>
					<th class="table-header">Rip</th>
					<th class="table-header">Transcode</th>
				</tr>
			</thead>
			<tbody>
				{#each tracks as track (track.id)}
					{@const preview = previewByTrack.get(track.id)}
					<JobTrackRow
						{job}
						{track}
						classLabel={titleClassLabel(track, refIndex)}
						chips={rowChips(trackToRow(track, refIndex), tracksAreSeries)}
						nameable={canNameVersion(track, tracks)}
						onedited={ontitleapplied}
						{preview}
						{tracksAreSeries}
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
						{onstageretried}
						{musicTracks}
						{canEditSongs}
						{onsongsave}
					/>
				{/each}
			</tbody>
		</table>
	</div>
</section>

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
