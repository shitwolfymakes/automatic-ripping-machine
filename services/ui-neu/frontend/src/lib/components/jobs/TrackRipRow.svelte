<script lang="ts">
	import TrackProgressRow from '$lib/components/jobs/TrackProgressRow.svelte';
	import { jobLive } from '$lib/stores/job-live.svelte';
	import { statusIcon } from '$lib/jobs/status-format';

	interface Props {
		jobId: string;
		trackId: string;
		/** Rip attempts so far; a new attempt starts the percent over. */
		attempts: number;
		/** A video disc (MakeMKV) waits on its save phase; anything else on the next report. */
		video: boolean;
	}

	let { jobId, trackId, attempts, video }: Props = $props();

	// The store draws the sample: the track's own at no less than its high-water (keyed by the attempt the sample
	// belongs to, so the page catching up does not reset it), else the job-level one naming this track, as sent.
	const drawn = $derived(jobLive.ripDrawn(jobId, trackId, attempts));
	const sample = $derived(drawn.sample);

	// Numbers, so the effect below reruns only when the drawn percent or its attempt changes, not on the
	// high-water it writes (which redraws the same percent).
	const drawnPct = $derived(sample?.pct ?? null);
	const drawnAttempt = $derived(drawn.attempt);

	$effect(() => {
		if (drawnAttempt !== null && drawnPct !== null) jobLive.noteRipPct(jobId, trackId, drawnAttempt, drawnPct);
	});
</script>

<TrackProgressRow
	testId="track-rip-row"
	label="Ripping"
	icon={statusIcon('ripping')}
	{sample}
	waitingText={video ? 'Waiting for MakeMKV' : 'Waiting for the next report'}
/>
