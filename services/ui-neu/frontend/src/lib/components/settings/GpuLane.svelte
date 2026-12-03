<script lang="ts">
	// The GPU video lane: an "Encodes at once" number input per enabled card
	// (a disabled card is not listed), saved through the GPU API when the
	// edit is committed (change, so blur; Enter leaves the input), into the
	// list this lane shares with the Transcode GPUs card above it. Each card
	// is a box at the lane's full width: its name and path on the left, its
	// limit at the right edge, level with the CPU and audio limits; the limit
	// wraps under the name when narrow. The card's state, chips and controls
	// stay in the Transcode GPUs list.
	// Used by Settings > Transcoding > Transcode concurrency and by the setup
	// walkthrough's Transcoding step. The limits are read-only to a guest
	// (no session), the same rule that keeps a guest out of Settings.
	import { SvelteMap } from 'svelte/reactivity';
	import type { GpuView } from '$lib/types/api.gen';
	import { updateGpu } from '$lib/api/gpus';
	import { isGuest } from '$lib/stores/auth';
	import { cardLimit, gpuLane } from '$lib/settings/concurrency-lanes';
	import { gpuVendorLabel } from '$lib/gpus/gpu-row-state';
	import ConcurrencyLane from './ConcurrencyLane.svelte';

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
	/** A card's refused limit, by card id: ours (not a whole number of 1 or more) or the server's. */
	const errors = new SvelteMap<string, string>();

	async function setLimit(g: GpuView, raw: string) {
		try {
			const updated = await updateGpu(g.id, { max_concurrent_tasks: cardLimit(raw) });
			errors.delete(g.id);
			gpus = gpus.map((x) => (x.id === g.id ? updated : x));
		} catch (e) {
			errors.set(g.id, (e as Error).message);
		}
	}

	function leaveOnEnter(e: KeyboardEvent) {
		if (e.key === 'Enter') (e.currentTarget as HTMLInputElement).blur();
	}
</script>

<ConcurrencyLane lane="gpu" title="GPU video encodes">
	{#snippet help()}
		<p class="field-help">
			One limit per card. An integrated GPU shares the processor's power and memory, so a second encode there also slows
			the CPU. Cards are added, probed and removed under
			{#if gpusHref}<a href={gpusHref}>Transcode GPUs</a>{:else}Transcode GPUs{/if}.
		</p>
		{#if loaded}<p class="field-help gpu-lane-summary tabular">{lane.summary}</p>{/if}
	{/snippet}
	{#if !loaded}
		<p class="field-help">Loading cards...</p>
	{:else}
		{#each lane.cards as g (g.id)}
			{@const error = errors.get(g.id)}
			<div class="stack stack-sm" data-testid="concurrency-card-{g.id}">
				<div class="panel-section gpu-lane-card">
					<span class="gpu-lane-card-name">{gpuVendorLabel(g.vendor)}</span>
					<span class="gpu-lane-card-detail">{g.device_path}</span>
					<div class="gpu-lane-card-limit">
						<span class="gpu-lane-card-detail">Encodes at once</span>
						<input
							type="number"
							min="1"
							step="1"
							inputmode="numeric"
							class="field-control field-control-number"
							aria-label="Encodes at once for {gpuVendorLabel(g.vendor)} {g.device_path}"
							aria-invalid={error ? 'true' : undefined}
							aria-describedby={error ? `gpu-lane-error-${g.id}` : undefined}
							value={g.max_concurrent_tasks}
							disabled={$isGuest}
							onchange={(e) => setLimit(g, e.currentTarget.value)}
							onkeydown={leaveOnEnter}
						/>
					</div>
				</div>
				{#if error}<p class="field-error gpu-lane-card-error" id="gpu-lane-error-{g.id}">{error}</p>{/if}
			</div>
		{/each}
	{/if}
</ConcurrencyLane>

<style>
	/* the lane summary reads as a figure: semibold, secondary */
	.gpu-lane-summary {
		font-weight: 600;
		color: var(--color-text-secondary);
	}
	/* a card's box: the panel section, at a row's tighter padding (its limit
	   inset matches the CPU and audio lanes'); the limit is pushed to the right
	   edge and wraps under the name, still at the right, when narrow */
	.gpu-lane-card {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.75rem;
		padding: 0.5rem 0.75rem;
		border-radius: var(--radius-md);
	}
	.gpu-lane-card-name {
		min-width: 3.5rem;
		font-size: 0.875rem;
		font-weight: 600;
		color: var(--color-text);
	}
	.gpu-lane-card-detail {
		min-width: 0;
		overflow-wrap: anywhere;
		font-size: 0.75rem;
		color: var(--color-text-secondary);
	}
	.gpu-lane-card-limit {
		display: flex;
		align-items: center;
		gap: 0.75rem;
		margin-left: auto;
		white-space: nowrap;
	}
	.gpu-lane-card-limit input {
		width: var(--lane-limit-width);
	}
	.gpu-lane-card-error {
		text-align: right;
	}
</style>
