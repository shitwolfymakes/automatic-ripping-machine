<script lang="ts">
	import TrackProgressRow from '$lib/components/jobs/TrackProgressRow.svelte';
	import { jobLive } from '$lib/stores/job-live.svelte';
	import { shownPct } from '$lib/jobs/high-water';
	import { currentRipSample, jobRipFallback } from '$lib/jobs/rip-progress';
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

	const current = $derived(currentRipSample(jobLive.ripTrack(trackId), attempts));

	// The high-water is keyed by the attempt the sample belongs to, so the page catching up does not reset it.
	// A rip that never sends per-track figures draws the job-level sample naming this track, as sent.
	const sample = $derived(
		current
			? {
					...current.live,
					pct: shownPct(jobLive.ripHighWater(trackId), current.attempts, current.live.pct).pct
				}
			: jobRipFallback(jobLive.get(jobId).rip, jobLive.ripSendsTrackFigures(jobId), trackId)
	);

	// A number, so the effect below reruns only when the drawn percent changes, not on the high-water it writes.
	const drawnPct = $derived(sample?.pct ?? null);

	$effect(() => {
		if (current && drawnPct !== null) jobLive.noteRipPct(jobId, trackId, current.attempts, drawnPct);
	});
</script>

<TrackProgressRow
	testId="track-rip-row"
	label="Ripping"
	icon={statusIcon('ripping')}
	{sample}
	waitingText={video ? 'Waiting for MakeMKV' : 'Waiting for the next report'}
/>
