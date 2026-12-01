<script lang="ts">
	import TrackProgressRow from '$lib/components/jobs/TrackProgressRow.svelte';
	import { jobLive } from '$lib/stores/job-live.svelte';
	import { shownPct } from '$lib/jobs/high-water';

	interface Props {
		jobId: string;
		trackId: string;
		/** Rip attempts so far; a new attempt starts the percent over. */
		attempts: number;
		/** A video disc (MakeMKV) waits on its save phase; anything else on the next report. */
		video: boolean;
	}

	let { jobId, trackId, attempts, video }: Props = $props();

	const live = $derived(jobLive.ripTrack(trackId));

	const sample = $derived(
		live ? { ...live, pct: shownPct(jobLive.ripHighWater(trackId), attempts, live.pct).pct } : null
	);

	// A number, so the effect below reruns only when the drawn percent changes, not on the high-water it writes.
	const drawnPct = $derived(sample?.pct ?? null);

	$effect(() => {
		if (drawnPct !== null) jobLive.noteRipPct(jobId, trackId, attempts, drawnPct);
	});
</script>

<TrackProgressRow
	testId="track-rip-row"
	label="Ripping"
	{sample}
	waitingText={video ? 'Waiting for MakeMKV' : 'Waiting for the next report'}
/>
