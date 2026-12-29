<script lang="ts">
	// A GPU's encoder chips in Settings > Transcoding > Transcode GPUs, saying whether and when it was tested and
	// which encoders its probe verified.
	import type { GpuView } from '$lib/types/api.gen';
	import { encoderKindLabel } from '$lib/gpus/encoder-kinds';
	import Glyph from '$lib/components/shared/Glyph.svelte';
	import TimeAgo from '$lib/components/shared/TimeAgo.svelte';

	let { gpu }: { gpu: GpuView } = $props();
</script>

<span class="gpu-encoder-chips">
	{#if !gpu.probed_at}
		<span class="chip chip-sm"><Glyph name="clock" class="h-3 w-3" />Not tested</span>
	{:else if gpu.encoder_kinds.length === 0}
		<span class="chip chip-sm chip-danger"><Glyph name="x" class="h-3 w-3" />Nothing verified</span>
	{:else}
		{#each gpu.encoder_kinds as kind (kind)}
			<span class="chip chip-sm chip-success"
				><Glyph name="check" class="h-3 w-3" />{encoderKindLabel(kind)} available</span
			>
		{/each}
	{/if}
	{#if gpu.probed_at}
		<span class="gpu-encoder-chips-tested" data-testid="gpu-tested">Tested <TimeAgo date={gpu.probed_at} /></span>
	{/if}
</span>

<style>
	.gpu-encoder-chips {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem;
		flex-shrink: 0;
		align-items: center;
	}
	.gpu-encoder-chips-tested {
		color: var(--color-text-muted);
	}
</style>
