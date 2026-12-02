<script lang="ts">
	import LiveProgressLine from '$lib/components/jobs/LiveProgressLine.svelte';
	import type { LiveSample } from '$lib/live/feeds';
	import type { Snippet } from 'svelte';

	interface Props {
		label: string;
		sample?: LiveSample | null;
		colorVar?: string | null;
		waitingText?: string;
		testId?: string;
		/** Replaces the progress line; receives the styled label to place in its own markup. */
		children?: Snippet<[Snippet]>;
	}

	let { label, sample = null, colorVar = null, waitingText, testId, children }: Props = $props();
</script>

{#snippet labelText()}
	<span class="track-progress-label">{label}</span>
{/snippet}

<tr data-testid={testId}>
	<td colspan="99" class="table-cell" data-label="">
		{#if children}
			{@render children(labelText)}
		{:else}
			<div class="stack-tight">
				{@render labelText()}
				<LiveProgressLine {sample} {colorVar} {waitingText} />
			</div>
		{/if}
	</td>
</tr>

<style>
	.track-progress-label {
		font-weight: 600;
	}
</style>
