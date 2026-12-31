<script lang="ts">
	import LiveProgressLine from '$lib/components/jobs/LiveProgressLine.svelte';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import type { LiveSample } from '$lib/live/feeds';
	import type { IconName } from '$lib/ui/icons/icon-names';
	import type { Snippet } from 'svelte';

	interface Props {
		label: string;
		/** Drawn at 14px before the label (the Ripping chip's rip). */
		icon?: IconName;
		sample?: LiveSample | null;
		colorVar?: string | null;
		waitingText?: string;
		testId?: string;
		/** Replaces the progress line; receives the styled label to place in its own markup. */
		children?: Snippet<[Snippet]>;
	}

	let { label, icon, sample = null, colorVar = null, waitingText, testId, children }: Props = $props();
</script>

{#snippet labelText()}
	<strong class="inline-flex items-center gap-1.5"
		>{#if icon}<Glyph name={icon} class="h-3.5 w-3.5" />{/if}{label}</strong
	>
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
