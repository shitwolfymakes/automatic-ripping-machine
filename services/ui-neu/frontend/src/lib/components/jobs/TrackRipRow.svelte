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

	// A sample from an earlier attempt (the hub replays the last frame for a minute, and the store keeps the old
	// attempt's sample through a retry) or one naming no attempt is no sample: the row waits and the high-water
	// is not noted. A sample from a later attempt is current: the backend bumps attempts when a title starts
	// without an event, so the page's count lags the ripper's frames until its next poll.
	const current = $derived.by(() => {
		const reported = jobLive.ripTrack(trackId);
		if (!reported || reported.attempts == null || reported.attempts < attempts) return null;
		return { live: reported, attempts: reported.attempts };
	});

	// The high-water is keyed by the attempt the sample belongs to, so the page catching up does not reset it.
	const sample = $derived(
		current
			? {
					...current.live,
					pct: shownPct(jobLive.ripHighWater(trackId), current.attempts, current.live.pct).pct
				}
			: null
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
	{sample}
	waitingText={video ? 'Waiting for MakeMKV' : 'Waiting for the next report'}
/>
