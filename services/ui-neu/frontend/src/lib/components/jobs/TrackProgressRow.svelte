<script lang="ts">
	import LiveProgressLine from '$lib/components/jobs/LiveProgressLine.svelte';
	import type { LiveSample } from '$lib/live/feeds';

	interface Props {
		label: string;
		sample: LiveSample | null;
		colorVar?: string | null;
		waitingText?: string;
		testId?: string;
	}

	let { label, sample, colorVar = null, waitingText, testId }: Props = $props();
</script>

<tr data-testid={testId}>
	<td colspan="99" class="table-cell" data-label="">
		<div class="stack-tight">
			<span class="track-progress-label">{label}</span>
			<LiveProgressLine {sample} {colorVar} {waitingText} />
		</div>
	</td>
</tr>

<style>
	.track-progress-label {
		font-weight: 600;
	}
</style>
