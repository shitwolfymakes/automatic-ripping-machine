<script lang="ts">
	import type { JobView, TrackView } from '$lib/types/api.gen';
	import type { JobProgressView } from '$lib/jobs/progress';
	import { jobLive } from '$lib/stores/job-live.svelte';
	import { nowItems, nowTone } from '$lib/jobs/now-panel';

	interface Props {
		job: JobView;
		tracks: TrackView[];
		/** The stage rail's view of the job (StageRail hands it to the content below it). */
		view: JobProgressView;
	}

	let { job, tracks, view }: Props = $props();

	// StageRail watches the job's live feed; this reads the same sample.
	let rip = $derived(jobLive.get(job.id)?.rip ?? null);
	let track = $derived(rip?.trackId ? jobLive.ripTrack(rip.trackId) : null);
	let items = $derived(nowItems({ job, tracks, view, rip, track }));
</script>

<!-- Where the job stands: the job editor design's strip under the stage rail. -->
<div class="now-panel" role="status" data-tone={nowTone(view)}>
	{#each items as item (item.label)}
		<div class="now-panel-item">
			<span class="now-panel-label">{item.label}</span>
			<span class="now-panel-value"
				>{item.value}{#if item.note}<span class="now-panel-note">{item.note}</span>{/if}</span
			>
		</div>
	{/each}
</div>
