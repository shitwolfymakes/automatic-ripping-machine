<script lang="ts">
	// The GPU video lane: an "Encodes at once" limit per enabled card (a
	// disabled card is not listed), saved through the GPU API as soon as it
	// is entered, into the list this lane shares with the Transcode GPUs card
	// above it. Used by Settings > Transcoding > Transcode concurrency and by
	// the setup walkthrough's Transcoding step.
	import type { GpuView } from '$lib/types/api.gen';
	import { updateGpu } from '$lib/api/gpus';
	import { isAdmin } from '$lib/stores/auth';
	import { cardLimit, gpuLane } from '$lib/settings/concurrency-lanes';
	import { gpuVendorLabel } from '$lib/gpus/gpu-row-state';
	import ConcurrencyLane from './ConcurrencyLane.svelte';
	import GpuInventoryRow from '$lib/components/shared/GpuInventoryRow.svelte';
	import InlineField from '$lib/components/shared/InlineField.svelte';

	interface Props {
		/** The GPU list, shared with the Transcode GPUs card. */
		gpus: GpuView[];
		/** Whether that card has loaded the list yet. */
		loaded: boolean;
		/** Where the Transcode GPUs card is, when it has a deep link (Settings). */
		gpusHref?: string;
	}
	let { gpus = $bindable(), loaded, gpusHref }: Props = $props();

	const lane = $derived(gpuLane(gpus));

	async function setLimit(g: GpuView, raw: string) {
		const updated = await updateGpu(g.id, { max_concurrent_tasks: cardLimit(raw) });
		gpus = gpus.map((x) => (x.id === g.id ? updated : x));
	}
</script>

<ConcurrencyLane lane="gpu" title="GPU video encodes">
	<p class="field-help">
		One limit per card. An integrated GPU shares the processor's power and memory, so a second encode there also slows
		the CPU. Cards are added, probed and removed under
		{#if gpusHref}<a href={gpusHref}>Transcode GPUs</a>{:else}Transcode GPUs{/if}.
	</p>
	{#if !loaded}
		<p class="field-help">Loading cards...</p>
	{:else}
		<p class="gpu-lane-summary">{lane.summary}</p>
		{#each lane.cards as g (g.id)}
			<div data-testid="concurrency-card-{g.id}">
				<GpuInventoryRow gpu={g}>
					{#snippet controls()}
						<span class="field-help">Encodes at once</span>
						<InlineField
							label="Encodes at once for {gpuVendorLabel(g.vendor)} {g.device_path}"
							value={String(g.max_concurrent_tasks)}
							type="number"
							min={1}
							canEdit={$isAdmin}
							onsave={(raw) => setLimit(g, raw)}
						/>
					{/snippet}
				</GpuInventoryRow>
			</div>
		{/each}
	{/if}
</ConcurrencyLane>

<style>
	.gpu-lane-summary {
		font-size: 0.875rem;
		font-variant-numeric: tabular-nums;
	}
</style>
